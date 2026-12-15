"""One chat turn for the GUI — the same steps the CLI talk
command takes, calling the same modules, in the same order.

1. The refusal gate runs first: a refused turn is never learned,
   never logged, never sent to a brain.
2. The turn is learned and stored BEFORE the brain is called, so
   a brain failure mid-turn can never lose the owner's words.
3. Live memories are retrieved as context (abstain = no context,
   never a guess), the brain generates, and the memories cited
   are noted as recalled.
4. The turn is logged, a curiosity is offered at most once, and
   the soak hook runs — all guarded so a failure there never
   breaks the reply.

``paths`` is a test hook only (a dict of file paths for the
memory store, corrections, people, profile, switches, soak
state, chat log and last-cited file). Production passes none
and the real files are used. This function never raises: any
failure is returned as {"ok": False, "error": ...} with the
words already safe in memory or in the chat log.
"""

import datetime
import json
import re
from pathlib import Path

from tools import brain, curiosity
from tools import dayreview
from tools import forever_memory as fm
from tools import vector_search as vs
from tools import project_note as projectmod
from tools import history_search
from tools import note_extract
from tools import safe_io
from tools import soak as soakmod

from gui import switches_info

BASE = Path(__file__).resolve().parent.parent


def _today():
    return datetime.date.today().isoformat()


# The plain no-brain message (V40.7): shown IN THE CHAT, with no
# brackets and no parroting of the owner's words. The message
# itself stays — only the shape changes.
NO_BRAIN_MESSAGE = "no brain is loaded, you have to load an LLM"


def phrase_in_own_words(kind, facts, generate_fn=None):
    """Ask the brain to phrase ``facts`` in its own words (V40.7:
    only the brain produces spoken words). Returns the brain's
    words stripped, or \"\" when the brain says nothing or fails.
    ``generate_fn`` is a test hook taking a prompt string and
    returning a runner-style {"ok", "text"} dict (or a plain
    string); with no hook the real local brain generates on the
    chat route. Never raises, never returns a canned line."""
    try:
        if generate_fn is None:
            def generate_fn(p, _b=brain):
                try:
                    return _b.generate("chat", p, max_tokens=180)
                except Exception:
                    return {"ok": False, "text": ""}
        from tools import say_it as _say
        return _say.phrase_with_brain(generate_fn, kind, facts)
    except Exception:
        return ""


def brain_fallback_reply(generate_fn=None):
    """One brain attempt at a fallback reply, for a turn whose
    brain gave back nothing. The brain phrases it in its own
    words, or says nothing — no fixed fallback string (V40.7).
    Returns the brain's words stripped, or \"\". Never raises."""
    return phrase_in_own_words("fallback", "", generate_fn=generate_fn)


def _log_chat(speaker, text, chat_log_path=None, project=None,
              legs=None):
    """Append one turn to runs/chat.jsonl. A failed append is
    returned as False and never stops the turn. When project is
    given (the current project's slug), the row carries it, so the
    review can group the day's turns by project. legs, when
    given, is the multi-part record for a helper reply finished
    across continuation passes (fixer #6): {"count": legs,
    "chars": [chars per leg]} — only ever on helper rows, only
    when the reply actually ran continuations. The review and
    the history search read only date/speaker/text/project, so
    the extra key is inert to them."""
    try:
        path = Path(chat_log_path) if chat_log_path else BASE / "runs" / "chat.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"date": _today(), "speaker": speaker, "text": text}
        if project:
            rec["project"] = project
        if legs:
            rec["legs"] = legs
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def log_chat_row(speaker, text, chat_log_path=None, project=None):
    """Public wrapper for _log_chat — the notifications-into-chat
    rule (the V11 pattern): a message Wren sends the owner is
    stored as a chat row FIRST (same text, "helper" speaker for
    Wren's words, "owner" for words the owner spoke), and only
    then shown on screen or in a popup. Returns True when the row
    was written; False when it was not — the caller must still
    show the message and say plainly that the chat write failed,
    never silently drop the message."""
    return _log_chat(speaker, text, chat_log_path, project=project)


def _save_last_cited(ids, last_cited_path=None):
    try:
        path = Path(last_cited_path) if last_cited_path else BASE / "runs" / "last_cited.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(path, {"ids": list(ids)})
    except OSError:
        pass


def _load_last_cited(last_cited_path=None):
    try:
        path = Path(last_cited_path) if last_cited_path else BASE / "runs" / "last_cited.json"
        ids = json.loads(path.read_text())["ids"]
        return [int(i) for i in ids] if isinstance(ids, list) else []
    except Exception:
        return []


def _soak_after_turn(text, stored_live, day, paths=None):
    """The soak hook, exactly as the CLI runs it: soak the turn
    (only when the loop switch is on), poll watched files, digest
    when the buffer is full. Never breaks the reply."""
    paths = paths or {}
    try:
        if not soakmod.soak_enabled(
                switches_path=paths.get("switches")):
            return None
        state = soakmod.load_state(paths.get("soak_state"))
        soakmod.append_turn(state, {"date": day, "speaker": "owner",
                                    "text": text}, stored_live)
        soakmod.check_watched(state, date=day)
        soakmod.save_state(state, paths.get("soak_state"))
        full, _reason = soakmod.is_full(state)
        if not full:
            return None
        return soakmod.digest(
            state_path=paths.get("soak_state"),
            store_path=paths.get("store"),
            corrections_path=paths.get("corrections"),
            people_path=paths.get("people"),
            switches_path=paths.get("switches"))
    except Exception:
        return None


def _handle_command_turn_inner(text, store, people, day, paths=None,
                               speaker="owner"):
    """Deterministic command turns (V15) — the GUI half of the
    same handler the CLI talk path runs (see main.py). Returns
    the reply string, or None when the turn is ordinary chat.
    Never raises. The wrapper _handle_command_turn runs
    before this one (corrections, taught phrasings,
    follow-ons, fuzzy words); the compound block below calls
    the wrapper per part, so each part gets the same
    treatment."""
    paths = paths or {}
    try:
        # What am I doing? (V40.7 Slice 3, item G): "what are
        # you doing?" / "how much do you have left?" — the
        # activity facts are stashed for the brain prompt and
        # the turn falls through to the brain, which answers
        # in its own words. Never a canned status line, and
        # never answered here: the brain phrases it. First, so
        # no door claims the question as a command.
        try:
            from tools import activity as _actmod
            if _actmod.stash_for_turn(
                    text, base=_tree_base(paths)):
                return None
        except Exception:
            pass
        # General cancel FIRST (Nov 14): "stop that", "never
        # mind", "don't do that" stops the running job — before
        # any other door, so a stop never also does the thing
        # it was meant to stop ("stop that, open Chrome" opens
        # nothing). It never touches the
        # permission gate, or any switch.
        from tools import cancel as cancelmod
        _stop_reply = cancelmod.handle_chat_turn(
            text, base=_tree_base(paths))
        if _stop_reply is not None:
            return _stop_reply
        # Trust (Nov 15): the trust door — "trust Violet",
        # "don't trust Violet anymore", "who do you trust" —
        # owner only — and the guard: a stranger's sensitive
        # ask goes to the owner first, never to a door. Both
        # run before any door that does things, so an unknown
        # speaker can never teach, flip, move, send, or scan
        # by talking. Ordinary chat is never blocked.
        from tools import trust as trustmod
        _trust_reply = trustmod.handle_chat_turn(
            text, speaker=speaker, base=_tree_base(paths))
        if _trust_reply is not None:
            return _trust_reply
        _guard_reply = trustmod.guard_turn(
            text, speaker=speaker, base=_tree_base(paths))
        if _guard_reply is not None:
            return _guard_reply
        # Shared moments (V40.10, human-like idea 5): the
        # owner telling a shared moment — "remember when we
        # watched that movie", "we watched a movie together"
        # — records it as a story Wren can bring up later
        # ("remember when..."), in its own words. The record
        # is the reply; the turn does not also go to the
        # brain.
        try:
            from tools import shared_moments as _smmod
            _sm_reply = _smmod.handle_shared_moment(
                text, base=_tree_base(paths))
            if _sm_reply is not None:
                return _sm_reply
        except Exception:
            pass
        # Compound requests (Nov 14): "open Chrome and look up
        # the weather" runs each part through the doors in
        # order, one reply covering both. Every part must look
        # like a command first ("dad", "30 minutes" and "a dog"
        # never do), so "remind me tonight to call mum and
        # dad" and "quiet for 2 hours and 30 minutes" run
        # whole, exactly as today. If the FIRST part matches
        # nothing, the whole turn runs as today (nothing ran
        # yet, so nothing is lost). If a LATER part matches
        # nothing, the parts that ran are kept and the missed
        # half is named plainly — never re-run, never silently
        # dropped.
        from tools import phrase_match as _pm
        _parts = _pm.split_commands(text)
        if (len(_parts) > 1 and all(
                _pm.looks_like_command(p) for p in _parts)):
            _replies = []
            _failed = None
            for _part in _parts:
                _r = _handle_command_turn(_part, store, people,
                                          day, paths, _record=False,
                                          speaker=speaker)
                if _r is None:
                    # V36 (doing test, Nov 18): a bare follow-on
                    # ("run it", "tell me what it says") refers
                    # to what the earlier part just did — skip
                    # it, never name it missed.
                    if _pm.is_follow_on(_part):
                        continue
                    _failed = _part
                    break
                _replies.append(_r)
            if _failed is None:
                return "\n".join(_replies)
            if _replies:
                _replies.append(
                    "I didn't catch the %r half — say it again "
                    "on its own?" % _failed)
                return "\n".join(_replies)
        # Proactive commands FIRST (Nov 13 rework): "talk
        # more", "stay quiet for a while", "that's enough" —
        # plain-word commands, not switches, answered here
        # before any other handler (a "talk more" turn is not
        # a people question and not a brain turn). The reply
        # is the command handler's own plain words.
        from tools import proactive_state as pstate
        handled, reply = pstate.handle_proactive_command(
            text, path=paths.get("proactive_state"))
        if handled:
            return reply
        _sw = switches_info.read_switches(paths.get("switches"))
        # Self-access (V27): the door for Wren changing itself
        # — "what did you change about yourself", "back
        # yourself up", "don't do that again", "undo that", and
        # yes/no answers to its own proposals. Owner only.
        # Runs right after the switches are read, before the
        # doors that do things.
        from tools import self_access as _samod
        _sa_reply = _samod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths),
            speaker=speaker)
        if _sa_reply is not None:
            return _sa_reply
        answer = fm.answer_people_question(
            store, people, text,
            use_graph=True)
        if answer is not None:
            return answer
        # Last-turn question (Phase 2 fix round, D19): "What did
        # I just ask you about?" — answered from the situation
        # record, never by the brain guessing from stale memory
        # rows. Right after the people questions, with the other
        # questions about the recorded conversation.
        from tools import last_turn as _ltmod
        _lt_reply = _ltmod.handle_chat_turn(
            text, base=_tree_base(paths))
        if _lt_reply is not None:
            return _lt_reply
        # Missing-file door (p4-02 fix, Nov 22): "Read the file
        # called notes.txt" was answered "The file called
        # notes.txt is empty" though notes.txt does not exist —
        # the decide brain picked "reply" and the brain invented
        # an answer. A read of a named file that is not there is
        # answered here, plainly, before the brain ever sees it.
        # Right after the last-turn door, with the other
        # questions answered from a record instead of a guess.
        from tools import missing_file as _mfmod
        _mf_reply = _mfmod.handle_chat_turn(
            text, base=_tree_base(paths))
        if _mf_reply is not None:
            return _mf_reply
        # Existence check (Nov 29): "Play me a song called X"
        # was answered by the brain with a promise to play a song
        # that does not exist — no door owned the turn (music_gen
        # only matches make/compose/generate, missing_file only
        # covers a named FILE). A named song is checked against
        # real sources (files on disk, memory, a web search when
        # the network is on) before the brain ever sees it: not
        # found / cannot verify is a plain refusal, found stashes
        # the fact for the talk reply. Right after the
        # missing-file door, with the other questions answered
        # from a record instead of a guess.
        from tools import existence as _exmod
        _ex_reply = _exmod.handle_chat_turn(
            text, store=store, base=_tree_base(paths),
            switches=_sw, switches_path=paths.get("switches"))
        if _ex_reply is not None:
            return _ex_reply
        from tools import past_talk as pastmod
        if pastmod.is_past_talk_question(text) and \
                _sw.get("memory_recall", True):
            result = pastmod.answer_past_talk(store, text, today=day)
            return result["answer"]
        from tools import briefing as briefmod
        handled, reply = briefmod.handle_briefing_command(store, text)
        if handled:
            return reply
        from tools import reply_drafting as draftmod
        handled, reply = draftmod.handle_turn(text, store=store)
        if handled:
            return reply
        # What can you do? (audit gap 2): the GUI half of the
        # same branch the CLI talk path runs (see main.py) —
        # answered from the live switch list, never by the brain
        # guessing.
        from tools import capabilities as capmod
        cap_reply = capmod.handle_capabilities_question(
            text, switches=_sw)
        if cap_reply is not None:
            return cap_reply
        # Switch flips (Nov 15, Stage 2, forgiving matching):
        # "turn on voice", "is the avatar on?" — flips a named
        # switch by chat, the same flip as the Switches tab.
        # Never master, the memory switches, or
        # the permission gate.
        from tools import switch_flip as flipmod
        flip_reply = flipmod.handle_chat_turn(
            text, switches_path=paths.get("switches"))
        if flip_reply is not None:
            return flip_reply
        # How do you feel about me? (Stage 5 S1): the GUI half
        # of the same branch the CLI talk path runs (see
        # main.py) — answered from the relationship record,
        # never by the brain guessing.
        from tools import relationship as relmod
        feel_reply = relmod.handle_feeling_question(
            text, base=_tree_base(paths))
        if feel_reply is not None:
            return feel_reply
        # Calculator: a sum in plain words or bare ("what is
        # 12 * 8?", "calc 2 + 3 * 4") is worked out by real code,
        # exactly, instead of the brain guessing the answer.
        # Ordinary chat is not a sum and falls through.
        from tools import calculator as calcmod
        calc_reply = calcmod.try_answer(text)
        if calc_reply is not None:
            return calc_reply
        # Ask my files (audit gap 1): the GUI half of the same
        # branch the CLI talk path runs (see main.py) — a
        # document question is answered from the library, quoted
        # with its citation. Off means the turn falls through
        # to the brain, as before.
        from tools import document_library as libmod
        lib_reply = libmod.handle_chat_turn(
            text, switch_on=_sw.get("ask_my_files", False))
        if lib_reply is not None:
            return lib_reply
        # Long-form writing (Stage 1): the GUI half of the same
        # branch the CLI talk path runs (see main.py) — the
        # outline is shown first and nothing is written until
        # she says go. No switch: writing runs when asked.
        from tools import writing as writemod
        write_reply = writemod.handle_chat_turn(text, switches=_sw)
        if write_reply is not None:
            return write_reply
        # Video maker (the GUI half of the same branch the CLI
        # talk path runs — see main.py): "make a video
        # explaining X", "make a music video for X", "make a
        # slideshow of X". background=True starts the render
        # and returns at once — the reply says it is being
        # made, the window never blocks, and the App's progress
        # watch (see gui/app.py _poll_video_render) shows the
        # stages in the status line and lands the finished row
        # in chat when the render is done.
        # Pictures and files in chat (V26): the old
        # Images-tab functions — list/show/describe/open a
        # picture — now as chat doors. The base is computed
        # here, not from _base: that name is only assigned
        # further down, before the backup door.
        from tools import chat_attach as attachmod
        _reply = attachmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if _reply is not None:
            return _reply
        # Saved pictures Wren wants to remember (V40.10):
        # "remember this", "save a picture of the screen",
        # "what pictures have you saved", "delete the picture
        # of X", "don't delete X" — the door answers, or None
        # and the turn carries on to the brain.
        from tools import saved_pictures as _savedmod
        _saved_reply = _savedmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if _saved_reply is not None:
            return _saved_reply
        # Message delivery (V40.10): "tell <name> <words>"
        # stores a message for later delivery, "what messages
        # are waiting?" lists them, "don't deliver that message
        # to <name>" records the decline — the door answers, or
        # None and the turn carries on to the brain.
        from tools import message_delivery as _msgmod
        try:
            from tools import speaker as _speakermod
            _owner_names = _speakermod.owner_names(people)
        except Exception:
            _owner_names = []
        _msg_reply = _msgmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths),
            speaker_name=speaker, owner_names=_owner_names)
        if _msg_reply is not None:
            return _msg_reply
        from tools import video_maker as videomod
        video_reply = videomod.handle_chat_turn(
            text, base=_tree_base(paths), background=True)
        if video_reply is not None:
            return video_reply
        # Music listening (the GUI half of the same branch the
        # CLI talk path runs — see main.py): "what's this song
        # like?", "is there piano in this?", "what kind of
        # music is this?" — one 10-second listen to the PC's
        # own sound, answered in plain words with the scores
        # as a hedge. Ask-only, no new switch. The listen
        # blocks the window while it runs (10 s of capture
        # plus inference) — a background listen is a
        # follow-up, not in this build.
        from tools import music_listen as listenmod
        listen_reply = listenmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if listen_reply is not None:
            return listen_reply
        # Hearing sounds (V36, the GUI half of the same branch
        # the CLI talk path runs — see main.py): a 10-second
        # listen to the microphone (room / outside sounds) or
        # the PC's own sound, answered in plain words with the
        # scores as a hedge, never a certainty. Ask-only, no
        # new switch; master OFF refuses
        # plainly here, never handed to the brain to guess at.
        # Music questions go to the music listener first (above)
        # — the patterns never overlap. General sounds, not just
        # music.
        from tools import sound_listen as soundmod
        sound_reply = soundmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if sound_reply is not None:
            return sound_reply
        # Blind modes (Stage 2, S5): the GUI half of the same
        # branch the CLI talk path runs (see main.py) — "blind
        # read <picture>" and friends, deterministic reads with
        # confidence, never a guess. The reply is spoken by the
        # GUI when Voice or Eyes-free mode is on, so the loop
        # closes for a blind owner without looking at the
        # screen. Off means the turn falls through to the
        # brain, as before.
        from tools import blind_modes as blindmod
        blind_reply = blindmod.handle_chat_turn(text, switches=_sw)
        if blind_reply is not None:
            return blind_reply
        from tools import chores as choresmod
        kind, target = choresmod.parse_chore(text)
        if kind is not None:
            if not _sw.get("files", True):
                return ("The files switch is OFF, so I cannot do " "chores right now. Turn the Files switch on in the Switches tab to do chores.")
            chore = choresmod.create_chore(kind, target)
            return choresmod.run_chore(chore)
        # Run a script (audit gap G1): "run workbench/sort.py"
        # runs a script Wren wrote, in the sandbox — the result
        # comes back as the reply. Only a turn that actually
        # names a .py file under workbench/ or projects/ takes
        # this branch; anything else falls through to the brain.
        # Forgiving (Nov 14): politeness around the ask lands,
        # and a negation before "run" refuses it.
        from tools import workbench as wbmod
        from tools import phrase_match as _pm
        _run_stripped = _pm.strip_politeness_keep_case(text)
        _run_match = re.search(
            r"\brun\s+(?:script\s+)?(.+?)\s*$", _run_stripped, re.I)
        if _run_match and not _pm.negated_before(
                _run_stripped, _run_match.start()):
            _ref, _args = wbmod.parse_script_ref(_run_match.group(1))
            if _ref:
                _result = wbmod.run_chat_script(
                    _ref, switches=_sw, base=_tree_base(paths),
                    args=_args)
                return wbmod.format_run_result(_result, _ref)
        # Grounding (Nov 14 sweep fix): "what is on the screen"
        # lists the numbered elements; "click element 3" picks
        # one by number, never coordinates. Only a turn that is
        # clearly about the screen takes this branch.
        from tools import grounding as groundmod
        ground_reply = groundmod.handle_chat_turn(text, switches=_sw)
        if ground_reply is not None:
            return ground_reply
        # Desktop (K/S/M, Nov 14 2026): "open Notepad" launches
        # an allowlist app, "type hello in Notepad" types it,
        # "press enter in Notepad" presses the key. Only a turn
        # that names an app Wren knows takes this branch.
        from tools import desktop as deskmod
        desk_reply = deskmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if desk_reply is not None:
            return desk_reply
        # Ask-a-spreadsheet (Nov 14 sweep fix): a turn naming a
        # CSV/XLSX file and a question about it.
        from tools import spreadsheet as sheetmod
        sheet_reply = sheetmod.handle_chat_turn(text)
        if sheet_reply is not None:
            return sheet_reply
        # Home (Nov 14 sweep fix): recipes, stock, translation.
        from tools import home as homemod
        home_reply = homemod.handle_chat_turn(
            text, base=_tree_base(paths))
        if home_reply is not None:
            return home_reply
        # Write-and-test place (Nov 14): "write a program to ..."
        # runs the place loop — the brain writes the program,
        # the sandbox tests it, the failure goes back to the
        # brain to fix, until one clean run proves it. "Test
        # workbench/x.py" runs one test; "is workbench/x.py
        # proven" says whether it is. Only a turn that is
        # clearly a write-and-test request takes this branch.
        from tools import write_and_test as wtmod
        wt_reply = wtmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if wt_reply is not None:
            return wt_reply
        from tools import skill_learning as skillmod
        what = skillmod.parse_skill_request(text)
        if what and _sw.get("skill_learning", False):
            return ("That is something I cannot do yet. Tell me "
                    "the exact tool you want me to find for %r, "
                    "and I will look for a free one — I install "
                    "nothing until you say yes to that exact tool."
                    % what)
        # The tree base, assigned here before the doors that use
        # it — it was assigned after them, so every turn that
        # reached this point raised UnboundLocalError and the
        # whole chain returned None (the do-channel never ran).
        _base = _tree_base(paths)
        # Feature help (V37): "teach me how to use the Tasks
        # screen" / "how do I use X" — the door gathers the true
        # facts for that feature and the brain explains them in
        # its own words (no canned reply). BEFORE teach-me: a
        # "teach me how to use X" turn is a help question about
        # the app, not a lesson for Wren — the teach-me door
        # would claim the "teach me" words first and answer
        # with what it needs to learn instead of explaining
        # the screen. The help door only matches the 14 named
        # features, so a real lesson ("teach you <name>") still
        # falls through to teach-me untouched.
        from tools import feature_help as _helpmod
        _reply = _helpmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        # Teach-me mode: guided lessons — "teach you <name>",
        # "teach step ...", "done showing", "that's right",
        # "practice", "prove it". The handler is state-gated:
        # an ordinary turn is never swallowed, and a start with
        # the switch off gets a plain answer instead of silence.
        # Typed chat is the owner by default (device-as-owner).
        from tools import teach_me as teachmod
        teach_reply = teachmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths),
            speaker=speaker)
        if teach_reply is not None:
            return teach_reply
        # Pen-testing: read-only recon — "check my machine",
        # "scan <target>", "deep scan <target>" (needs an explicit
        # yes), "what security tools are installed". Phrase-gated:
        # an ordinary turn is never swallowed, and a start with
        # the security switch off gets a plain answer instead of
        # silence. Typed chat is the owner by default
        # (device-as-owner).
        from tools import pentest as penmod
        pen_reply = penmod.handle_chat_turn(
            text, switches=_sw, base=_tree_base(paths))
        if pen_reply is not None:
            return pen_reply
        # Unknowable questions (V37): "what is my neighbour's
        # dog's favourite food" / "how many grains of sand are
        # on the beach" — no model could know these, and the 1B
        # invents answers for them. The door gathers the facts
        # and the brain explains in its own words that it
        # doesn't know (or the plain "I don't know" when no
        # brain is loaded). Right after feature help and before
        # backup, music and the day door, for the same reason:
        # a question must never run a backup, start a tune, or
        # run the day's tasks instead of being answered.
        from tools import unknowable as _unkmod
        _reply = _unkmod.handle_chat_turn(
            text, switches=_sw, base=_base, store=store,
            people=people)
        if _reply is not None:
            return _reply
        # New doors (Nov 14, forgiving matching): backup,
        # agenda, letters, picture, tune, web search, browser
        # open, invoices, calendar. Each module's
        # handle_chat_turn returns None when the turn is not
        # its ask, so an ordinary turn falls through to the
        # brain untouched.
        from tools import backup as backupmod
        _reply = backupmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import agenda as agendamod
        _reply = agendamod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import tasks_door as tasksdoormod
        _reply = tasksdoormod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import letters as lettersmod
        _reply = lettersmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import image_gen as imagemod
        _reply = imagemod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import music_gen as musicmod
        _reply = musicmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        # No research door here any more (Nov 22, B4 fix): a lookup
        # used to be answered by the research door before the
        # brain ever saw the turn. Research asks now fall through
        # to the do-channel below — the deterministic research
        # rule (weather / bare current-events) or the decision
        # brain (lookup verbs) runs the search, and the talk
        # brain answers with the result in view.
        from tools import browser as browsermod
        _reply = browsermod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import desk as deskmod
        _reply = deskmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import calendar as calmod
        _reply = calmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        from tools import tracker as trackermod
        _reply = trackermod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        # File ops (Nov 15, Stage 2, forgiving matching): move,
        # copy, delete (confirm-first), rename, change a
        # document's title, edit a document — snapshot before
        # the change, "undo that" puts it back. Never Wren's
        # own code, never system files.
        from tools import file_ops as fileopsmod
        _reply = fileopsmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        # Day of work (V36): "handle all my work for the day" /
        # "open the tasks file and handle everything on it" — the
        # tasks file on the Desktop is opened and worked through,
        # and the day report is the reply. Before the make-a-way
        # fallback, so the offer never swallows a day ask.
        from tools import do_channel as _domod
        _day_reply = _domod.handle_day_turn(
            text, switches=_sw, base=_base)
        if _day_reply is not None:
            return _day_reply
        # Make a way (Nov 15, Stage 2): the LAST door. A turn
        # that asks Wren to do something no door owns gets the
        # offer — write a program for it, look it up, or be
        # taught — instead of a reply that only talks about it.
        from tools import make_a_way as mawmod
        _reply = mawmod.handle_chat_turn(
            text, switches=_sw, base=_base)
        if _reply is not None:
            return _reply
        # Do-channel (V36): the LAST step — after every
        # deterministic door returned None. One short
        # grammar-constrained decision (never the talk reply),
        # then the action runs and its observation rides into
        # the talk reply via the stash, so the turn falls
        # through to the brain instead of returning here. The
        # CLI half runs the same block (see main.py) — a guest
        # turn never drives the PC on either front-end.
        # Owner only: a guest turn never drives the PC.
        # master OFF kills the channel inside
        # decide(); a failure there is a plain reply (None),
        # never a broken turn.
        if speaker == "owner":
            try:
                from tools import do_channel as _domod
                _decision = _domod.decide(text, _sw)
            except Exception:
                _decision = None
            if isinstance(_decision, dict):
                _do_action = _decision.get("action")
                if _do_action == "ask":
                    _q = (_decision.get("args") or {}).get(
                        "question") or ""
                    if _q:
                        # Identity guard (V37, integration fix):
                        # the question is the brain's own words,
                        # returned straight to the owner — it passes
                        # the guard like every other brain reply.
                        try:
                            from tools import identity_guard as _idg
                            _q = _idg.guard_reply(
                                _q, fm.owner_name(people, store),
                                app_name=fm.app_name(store),
                                app_names=fm.app_names(store))[0]
                        except Exception:
                            pass
                        return _q
                elif _do_action == "plan":
                    return _domod.run_plan(text, _sw, base=_base)
                elif _do_action == "day":
                    return _domod.run_day(text, _sw, base=_base)
                elif _do_action not in (None, "reply"):
                    _execd = _domod.execute(
                        _do_action, _decision.get("args") or {}, _sw,
                        decision=_decision,
                        decision_prompt=_decision.get(
                            "decision_prompt"),
                        shortlist=_decision.get("shortlist"),
                        base=_base, asked=text)
                    if isinstance(_execd, dict):
                        if _execd.get("action") == "ask" and \
                                _execd.get("question"):
                            # ReAct stop-and-ask (Nov 21): the loop
                            # stopped instead of running a side-effect
                            # step on a re-plan, or the re-plan found
                            # nothing to try. The question is returned
                            # directly, and it sets NO pending record —
                            # the owner answers it as a fresh turn, so
                            # a "yes" cannot loop back into the same
                            # turn (audit §3 D4).
                            return _execd["question"]
                        if _execd.get("refusal"):
                            return _execd["refusal"]
                        _obs = (_execd.get("observation")
                                or _execd.get("error") or "")
                        if _obs:
                            _domod.stash_observation(
                                text, _obs, action=_do_action,
                                ok=bool(_execd.get("observation")))
                        elif _execd.get("action") == "reply":
                            return None
                        # An executed action with no observation
                        # still falls through to the talk reply,
                        # which says what happened in its own words.
    except Exception:
        return None
    return None


def _handle_command_turn(text, store, people, day, paths=None,
                         _record=True, speaker="owner"):
    """The talk-path wrapper (Nov 15, Stage 2, forgiving
    matching) — the GUI half of the wrapper the CLI talk
    path runs (see main.py): self-corrections, taught
    phrasings, standing likes, follow-ons and garbled words
    around the deterministic doors. Returns the reply
    string, or None when the turn is ordinary chat. Never
    raises. Same order as the CLI wrapper: correction
    pre-pass (the discarded instruction is recorded so "the
    other one" can run it), teaching doors before the alias
    lookup, alias rewrite, the outstanding "Did you
    mean...?" question, follow-ons ("do it again", "the
    other one", "that one" — never a bare "that" / "it" /
    "do it"), the doors themselves, then the fuzzy fallback
    for garbled words and paraphrases. Only the outermost
    call records the last action (_record=False on the
    compound recursion). A real compound skips the
    whole-turn rewrite and correction — each part gets its
    own treatment through the recursion.
    """
    try:
        from tools import phrase_match as _pm
        from tools import dialogue_state as _ds
        from tools import talk_fallback as _tf
        _base = _tree_base(paths)
        _stripped = _pm.strip_politeness_keep_case(text or "")
        if not _stripped:
            return None
        _text = text
        _parts = _pm.split_commands(_text)
        _real_compound = (len(_parts) > 1 and all(
            _pm.looks_like_command(p) for p in _parts))
        if not _real_compound:
            _corrected, _discarded = _pm.correct_turn(_text)
            if _discarded:
                _ds.record_options(
                    [{"label": _discarded, "command": _discarded},
                     {"label": _corrected, "command": _corrected}],
                    base=_base)
                _text = _corrected
                _stripped = _pm.strip_politeness_keep_case(_text)
        from tools import preferences as _pref
        _taught = _pref.handle_chat_turn(_text, base=_base)
        if _taught is not None:
            return _taught
        from tools import aliases as _alias
        _taught = _alias.handle_chat_turn(_text, base=_base)
        if _taught is not None:
            return _taught
        if not _real_compound:
            _found = _alias.lookup_alias(_text, base=_base)
            if _found is not None:
                _text = _found[0]
                _stripped = _pm.strip_politeness_keep_case(_text)
        _pend = _ds.take_pending(base=_base)
        if _pend is not None and _pend.get("kind") == "missed_checkin":
            # A missed-reminder check-in ("did you make
            # it?"): yes marks the reminder done, no offers
            # help or a new reminder, anything else lets the
            # question lapse and the turn carries on as a
            # new turn.
            from tools import reminder_tick as _rt
            _ans = _rt.answer_checkin(_pend, _stripped, base=_base)
            if _ans is not None:
                return _ans
        elif _pend is not None:
            _canonical = _pend.get("canonical") or ""
            if _pm.match_exact(_stripped, _tf.YES_PHRASES):
                _r = _handle_command_turn_inner(
                    _canonical, store, people, day, paths,
                    speaker=speaker)
                if _r is not None:
                    if _record:
                        _ds.record_action(_canonical, _r,
                                          base=_base)
                    return _r
                _text = _canonical
                _stripped = _pm.strip_politeness_keep_case(_text)
            elif _pm.match_exact(_stripped, _tf.NO_PHRASES):
                return "Okay — I won't do that."
        if _stripped.lower() not in ("that", "it", "do it",
                                     "do that"):
            _follow = _ds.resolve_follow_on(_text, base=_base)
            if _follow:
                _text = _follow
                _stripped = _pm.strip_politeness_keep_case(_text)
        _reply = _handle_command_turn_inner(
            _text, store, people, day, paths, speaker=speaker)
        if _reply is not None:
            if _record:
                _ds.record_action(_text, _reply, base=_base)
            return _reply
        _fuzzy_reply, _acted = _tf.fuzzy_fallback(
            _text,
            lambda t: _handle_command_turn_inner(
                t, store, people, day, paths, speaker=speaker),
            base=_base)
        if _fuzzy_reply is not None:
            if _record and _acted:
                _ds.record_action(_acted, _fuzzy_reply, base=_base)
            return _fuzzy_reply
        return None
    except Exception:
        return None


def _tree_base(paths):
    """The tree the relationship record lives in, from the
    paths the turn was given — the parent of the parent of the
    store file (``<tree>/self/memories.json`` in production).
    None when no store path was given, which means the live
    tree (the production GUI calls chat_turn with no paths).
    The in-process tests pass tmp store paths, so their turns
    file feelings under tmp and never touch the live record."""
    try:
        store = (paths or {}).get("store")
        if not store:
            return None
        return str(Path(store).resolve().parent.parent)
    except Exception:
        return None


def chat_turn(text, paths=None, owner_rec=None, attachments=None,
              name_flow=None, reply_to_name=None):
    """Run one owner turn and return a result dict:

    {"ok": True, "reply": str, "rule_only": bool,
     "model": str|None, "curiosity": dict|None,
     "correction": bool, "error": None}
    or {"ok": False, "error": str, "reply": str|None, ...}.

    ``rule_only`` is True when no brain was loaded and the reply
    is the plain rule echo — the GUI shows that plainly instead
    of dressing it up as a model reply.

    ``reply_to_name`` is the name of the person being answered
    (a live-room reply): the brain addresses them by name
    naturally inside the reply, as part of a sentence — never
    as a "To Name:" label (V40.7).

    ``owner_rec`` is an optional OwnerRecognition (Stage 5 S7):
    when given, the talker check runs through it, so a typed
    "it's me" also binds the face in view for this session,
    and a pending "which face are you?" is answered first.
    Without it the talker check runs exactly as before.

    ``name_flow`` is an optional BindingChatFlow (Nov 28,
    V40.2 — Q1): when given, a binding turn — "That is
    Person 1, Violet", or a bare "That's Violet" answering
    the room's "Who is that?" — is answered here, after the
    talker check and before the command branches, without
    reaching the brain. The binding lives in RAM for this
    session only. The flow never swallows ordinary chat:
    handle() returns handled=False unless the turn names a
    face in view.
    """
    paths = paths or {}
    text = (text or "").strip()
    if not text:
        return {"ok": False, "reply": None, "rule_only": False,
                "model": None, "curiosity": None, "correction": False,
                "error": "Write something first — an empty message "
                         "was not sent."}
    # The owner typing is activity: the response window and the
    # real-pause rule read it, so a chat turn resets the pause.
    try:
        from tools import proactive_state as pstate
        pstate.note_owner_activity(path=paths.get("proactive_state"))
    except Exception:
        pass
    day = _today()
    try:
        store = fm.load_memories(paths.get("store"))
        log = fm.load_corrections(paths.get("corrections"))
        people = fm.load_people(paths.get("people"))
        profile = fm.load_profile(paths.get("profile"))
    except Exception:
        store = fm.empty_store()
        log = fm.empty_corrections()
        people = fm.empty_people()
        profile = fm.empty_profile()

    def _save_all():
        for call in (
                lambda: fm.save_memories(store, paths.get("store")),
                lambda: fm.save_corrections(log, paths.get("corrections")),
                lambda: fm.save_people(people, paths.get("people"))):
            try:
                call()
            except OSError:
                pass
        if profile.get("words"):
            try:
                fm.save_profile(profile, paths.get("profile"))
            except OSError:
                pass

    # Quick voice notes: a "remember this: ..." turn is stored as
    # a voice note, and "what did I note?" lists them — before any
    # correction or learning runs on the turn. Same hook as the
    # CLI talk command.
    from tools import voice_notes as notesmod
    note_result = notesmod.handle_turn(store, text, date=day)
    if note_result["action"] in ("stored", "listed"):
        _log_chat("owner", text, paths.get("chat_log"),
                  project=projectmod.current_slug())
        # The confirmation reply is a message Wren sends the
        # owner — it gets its own chat row too, or it vanishes
        # from the history the moment the window closes.
        _log_chat("helper", note_result["reply"], paths.get("chat_log"))
        if note_result["action"] == "stored":
            _save_all()
        return {"ok": True, "reply": note_result["reply"],
                "rule_only": False, "model": None, "curiosity": None,
                "correction": False, "error": None}
    # Who is talking (V15, #22; Stage 5 S7 owner recognition):
    # the owner says who is talking in plain words. A guest
    # turn is never filed as the owner's facts — the speaker
    # below is what learn_turn and correct() receive. Same
    # logic as the CLI talk path (see main.py). With an
    # OwnerRecognition given, the talker check runs through
    # it: a typed "it's me" also binds the face in view for
    # this session, and a pending "which face are you?" is
    # answered first (typed() saves the talker itself after
    # a change, so this branch must not save it again).
    # Without one, exactly as before.
    from tools import speaker as speakermod
    _talker_saved = False
    if owner_rec is not None:
        try:
            _changed, _talker_reply, _speaker = owner_rec.typed(
                text, owner_names=speakermod.owner_names(people))
        except Exception:
            _changed, _talker_reply, _speaker = False, "", "owner"
        _talker_saved = True
    else:
        try:
            talker = speakermod.load_talker()
            _changed, _talker_reply = talker.parse_turn(
                text, owner_names=speakermod.owner_names(people))
        except Exception:
            talker = speakermod.TalkerTracker()
            _changed, _talker_reply = False, ""
        _speaker = talker.speaker_for_learn()
    # Trust (Nov 15): who is talking, for the doors — the
    # owner, a named person, or a guest. The doors need the
    # NAME, not just "guest": a trusted Violet and a stranger
    # Sam are both "guest" to learn_turn, and opposite to
    # trust. In the plain branch the talker in memory is the
    # fresh one (it is only saved below); with an
    # OwnerRecognition it was saved by typed(), so re-read
    # it there.
    if owner_rec is not None:
        try:
            _tt = speakermod.load_talker()
            _trust_speaker = ("owner" if _tt.is_owner()
                              else (_tt.name or "guest"))
            _trust_name = _tt.name if _tt.role == "named other" \
                else None
        except Exception:
            _trust_speaker = _speaker
            _trust_name = None
    else:
        _trust_speaker = ("owner" if talker.is_owner()
                          else (talker.name or "guest"))
        _trust_name = talker.name if talker.role == "named other" \
            else None
    if _changed:
        # Trust (Nov 15): a named person Wren doesn't know yet
        # gets the ask — never auto-trusted. The question rides
        # on the talker-change reply, so the owner hears it
        # while the new person is right there.
        try:
            from tools import trust as _trustmod
            if _trust_name:
                _q = _trustmod.maybe_propose(
                    _trust_name, base=_tree_base(paths))
                if _q:
                    _talker_reply = _talker_reply + " " + _q
        except Exception:
            pass
        _log_chat("owner", text, paths.get("chat_log"),
                  project=projectmod.current_slug())
        _log_chat("helper", _talker_reply, paths.get("chat_log"))
        if not _talker_saved:
            try:
                speakermod.save_talker(talker)
            except Exception:
                pass
        return {"ok": True, "reply": _talker_reply,
                "rule_only": False, "model": None, "curiosity": None,
                "correction": False, "error": None}
    # Session-only name binding (Nov 28, V40.2 — Q1): the room
    # asked "Who is that?" about a face, and the owner answers
    # in chat — "That is Person 1, Violet", or a bare "That's
    # Violet". The binding is confirmed in the flow, lives in
    # RAM for this session only, and the turn is answered here
    # without reaching the brain — a name answer is not a
    # question for Wren. The flow never swallows ordinary chat:
    # handle() returns handled=False unless the turn names a
    # face in view.
    if name_flow is not None:
        try:
            # The relation rides separately (Nov 28, V40.2 —
            # voice binding, §11): "That's Violet, she's my
            # girlfriend" reaches the flow as "That's Violet"
            # with "my girlfriend" as the note, so the flow's
            # bare-name pattern matches and the record keeps
            # the relation.
            _flow_text, _rel_note = fm.strip_pronoun_relation(text)
            _handled, _name_reply = name_flow.handle(
                _flow_text, note=_rel_note)
        except Exception:
            _handled, _name_reply = False, ""
        if _handled:
            _log_chat("owner", text, paths.get("chat_log"),
                      project=projectmod.current_slug())
            _log_chat("helper", _name_reply, paths.get("chat_log"))
            # A confirmed binding files the person record —
            # the NAME, never the face: the face link is
            # session-only and never lands in memory, but the
            # name must be remembered like any told name, so
            # later turns can recall who Violet is. The record
            # holds the name only (no label, no face); the
            # chat log above holds the turn itself, so the day
            # review sees it too. Only a confirmation files
            # anything — the question turn files nothing.
            try:
                _bound = getattr(name_flow, "last_bound", None)
                if _bound:
                    _bname = _bound[1] if len(_bound) > 1 else None
                    _bnote = _bound[2] if len(_bound) > 2 else ""
                    if _bname:
                        fm.remember_person(
                            people, _bname, note="met in the room",
                            speaker_role="named other", date=day)
                        if _bnote:
                            # The relation the owner told with
                            # the name ("she's my girlfriend")
                            # rides the binding as its note.
                            fm.remember_person(
                                people, _bname, note=_bnote,
                                speaker_role="named other", date=day)
                        _save_all()
                    try:
                        name_flow.last_bound = None
                    except Exception:
                        pass
            except Exception:
                pass
            return {"ok": True, "reply": _name_reply,
                    "rule_only": False, "model": None, "curiosity": None,
                    "correction": False, "error": None}
    # Command branches (V15): people questions, past-talk,
    # briefing, reply drafting, chores, skill requests — answered
    # deterministically, before any correction or learning runs
    # on the turn, so a command is never filed as a fact.
    _cmd_reply = _handle_command_turn(text, store, people, day, paths,
                                      speaker=_trust_speaker)
    if _cmd_reply is not None:
        _log_chat("owner", text, paths.get("chat_log"),
                  project=projectmod.current_slug())
        _log_chat("helper", _cmd_reply, paths.get("chat_log"))
        return {"ok": True, "reply": _cmd_reply,
                "rule_only": False, "model": None, "curiosity": None,
                "correction": False, "error": None}
    # Introductions (Fix 4): explicit introductions record the
    # person, so the next turn knows who this is. Every intro in
    # the turn is filed (Fix 5: two people, one turn), before
    # the correction pass on purpose. Only explicit phrasing
    # counts — a passing mention never creates a record. Guest
    # turns never file people either. Never breaks a reply.
    try:
        if _speaker == "owner":
            for _name, _role, _note in fm.detect_introductions(text):
                fm.remember_person(people, _name, note=_note,
                                   speaker_role=_role, date=day)
            _save_all()
    except Exception:
        pass
    try:
        corr = fm.correct(store, text, speaker=_speaker, date=day,
                          last_cited_ids=_load_last_cited(
                              paths.get("last_cited")),
                          log=log, people=people, profile=profile)
    except Exception:
        corr = {}
    _log_chat("owner", text, paths.get("chat_log"),
              project=projectmod.current_slug())
    try:
        dayreview.mark_processed(
            {"date": day, "speaker": "owner", "text": text},
            path=paths.get("processed"))
    except Exception:
        pass
    if corr.get("reply_text"):
        # A teaching turn still teaches (same as the CLI path) —
        # but only a teaching turn: a correction reply's content is
        # already stored by the correction itself.
        learned = {"stored": None}
        if corr.get("teaching"):
            try:
                learned = fm.learn_turn(store, text, speaker=_speaker,
                                        date=day, log=log, profile=profile,
                                        people=people)
            except Exception:
                learned = {"stored": None}
            # Relationship record (Stage 5 S1): a teaching turn
            # still carries a tone — judged, never guessed.
            try:
                from tools import relationship as relmod
                _sw_here = switches_info.read_switches(
                    paths.get("switches"))
                relmod.record_owner_turn(
                    text, "owner turn (GUI)", _speaker,
                    _sw_here.get("memory_write", True),
                    base=_tree_base(paths), today=day,
                    memory_store=store)
            except Exception:
                pass
        _save_all()
        # Same as the voice-note path above: the correction reply
        # is Wren's message to the owner, so it gets a chat row.
        # Middle-way forget fix (2026-11-12): a teaching turn
        # about a forgotten topic is held back by learn_turn —
        # the ask-back rides on the reply, in plain words.
        _reply = corr["reply_text"]
        if learned.get("ask_back"):
            _reply = _reply + " " + learned["ask_back"]
        _log_chat("helper", _reply, paths.get("chat_log"))
        _soak_after_turn(text, True, day, paths)
        return {"ok": True, "reply": _reply,
                "rule_only": False, "model": None, "curiosity": None,
                "correction": True, "error": None}
    # memory_write OFF means nothing is filed this turn — the
    # words are still in the chat log, just not in memory.
    _sw = switches_info.read_switches(paths.get("switches"))
    if _sw.get("memory_write", True):
        try:
            learned = fm.learn_turn(store, text, speaker=_speaker,
                                    date=day, log=log, profile=profile,
                                    people=people)
        except Exception:
            learned = {"stored": None}
        # Open loop from talk (Phase 3 fix round, GAP 3): a
        # turn stating an unfinished task, worry or promise
        # files the loop row through the same writer the
        # `memory add open_loop` command uses — owner only,
        # memory_write on only. _save_all() below saves it.
        if _speaker == "owner":
            try:
                _loop = fm.detect_open_loop(text)
                if _loop:
                    fm.store_open_loop(store, _loop,
                                       source="talk turn", date=day)
            except Exception:
                pass
    else:
        learned = {"stored": None}
    # Relationship record (Stage 5 S1): the owner's tone this
    # turn, judged by Wren — owner turns only, memory_write
    # on only; unclear turns file nothing. Never breaks a reply.
    try:
        from tools import relationship as relmod
        relmod.record_owner_turn(
            text, "owner turn (GUI)", _speaker,
            _sw.get("memory_write", True), base=_tree_base(paths),
            today=day, memory_store=store)
    except Exception:
        pass
    _save_all()
    try:
        r = brain.route("chat")
    except Exception:
        r = {"model": None}
    prompt = text
    used_ids = []
    letter_rows = []
    # memory_recall OFF means the reply uses no memory rows and
    # no history look-back.
    if r.get("model") and _sw.get("memory_recall", True):
        try:
            # The vector leg, wired in (V40): the talk turn
            # searches by meaning as well as words — a missing
            # or broken embedder falls back to the keyword +
            # graph search this has always done, never a crash.
            hits = vs.talk_recall(store, text,
                                  top_k=brain.talk_memory_top_k(r),
                                  people=people)
        except Exception:
            hits = []
        if hits:
            lines = [fm.memory_block_line(h["row"]) for h in hits]
            prompt = fm.format_memory_block(lines, text, has_rows=True)
            used_ids = [h["row"]["id"] for h in hits]
            letter_rows = [h["row"] for h in hits
                         if fm.is_letter_row(h["row"])]
        # Voice notes: a later turn recalling a note's topic gets
        # the note's own wording ("From a voice note on <date>:").
        try:
            note_lines = notesmod.notes_for_reply(
                store, text, profile=profile, date=day)
        except Exception:
            note_lines = []
        if note_lines:
            base = lines if hits else []
            prompt = fm.format_memory_block(base + note_lines, text,
                                            has_rows=bool(hits))
        # Full-history look-back (2026-11-09): same as the CLI talk
        # path (see main.py) — a past question, or a named known
        # person or project, searches the whole saved conversation
        # for the exact turns, labelled as conversation, never as
        # memory rows. Ordinary chat never triggers it.
        try:
            _history = history_search.history_block_for_turn(
                text,
                people_names=list((people or {}).get("people", {}).keys()),
                project_names=projectmod.project_names(),
                chat_log_path=dayreview.CHAT_LOG)
        except Exception:
            _history = ""
        if _history:
            prompt = _history + "\n\n" + prompt
    # Who this is (Fix 4): the owner's people record — and any
    # known person named in this turn — as a dedicated line
    # OUTSIDE the top-k count, so identity never competes with
    # project rows for retrieval slots. Goes first, so the
    # project note (prepended below) still sits above it.
    try:
        _identity = fm.identity_context(people, text)
    except Exception:
        _identity = ""
    if _identity:
        prompt = _identity + "\n\n" + prompt
    # Current-project note: always in context, outside the top-k
    # count — the same note the CLI talk path prepends (see main.py).
    # The note is kept current by the separate extraction pass
    # after the reply (see below), not by an instruction in this
    # prompt — the main reply is never told to emit NOTE: lines
    # and never constrained.
    # The kernel tier comes from the ROUTE — the model actually
    # running — not the machine's RAM: a 1B brain on a big
    # machine still has a 1024-token prompt budget (defect D,
    # 2026-11-11). On the phone tier the project note is capped
    # to whole lines and the capabilities block is the compact
    # form, so a memory row still fits the budget.
    try:
        from tools import persona as personamod
        _ktier = personamod.kernel_tier(
            r.get("tier") if isinstance(r, dict) else None)
    except Exception:
        _ktier = "mid"
    try:
        prompt = projectmod.with_project_context(
            prompt,
            max_chars=(projectmod.PROJECT_NOTE_PHONE_CHARS
                       if _ktier == "low" else None))
    except Exception:
        pass
    # Persona kernel + pinned profile (V15, #20/#21): who Wren
    # is and what stays true about the owner, first in the
    # prompt, never trimmed to zero. Guarded — a failure leaves
    # the prompt as it was.
    try:
        from tools import memory_tiers as tiersmod
        from tools import persona as personamod
        from tools import capabilities as capmod
        _tier = personamod.kernel_tier(
            r.get("tier") if isinstance(r, dict) else None)
        # Self-summary guide (V28, item 9): the guide reads the
        # FULL summary + the situation before the brain is
        # called and steers through DECISIONS. The tone it
        # picks chooses among the kernel's three fixed style
        # lines — never a summary line in the prompt on an
        # ordinary turn. An empty summary leaves the tier's own
        # style, exactly as before. Guarded, like the rest of
        # this block — a failure leaves the prompt as it was.
        _style = None
        try:
            from tools import self_guide as _guidemod
            _steer = _guidemod.steer(text, tier=_tier,
                                     switches=_sw,
                                     base=_tree_base(paths))
            _style = _steer.get("tone")
        except Exception:
            _style = None
        _profile_block = tiersmod.build_profile_block(profile, tier=_tier)
        # Situation model (Nov 21, deeper understanding,
        # direction 1): what is going on, in plain lines, rides
        # in the brain's context — the record is re-injected
        # every turn, so the reply is built from an explicit
        # record of the situation instead of from what the
        # brain happens to hold. Empty when nothing is
        # recorded. Guarded, like the rest of this block.
        try:
            from tools import dialogue_state as _dsmod
            _situation_block = _dsmod.situation_text(
                base=_tree_base(paths))
        except Exception:
            _situation_block = ""
        # Day ahead (V40.10, Gate 4): one line — the next
        # event only ("Next: dentist, 2pm") — in the trimmable
        # context region beside the situation, shedding before
        # kernel/request like any other context line. Not the
        # whole day, never the whole calendar. Empty when
        # there is nothing next. Guarded, like the rest of
        # this block.
        try:
            from tools import calendar as _calmod
            _day_ahead = _calmod.day_ahead_line(
                base=_tree_base(paths))
        except Exception:
            _day_ahead = ""
        # Looking out for Bunny (V40.10, human-like idea 8):
        # one plain care line when her words say she is tired,
        # upset, or confused — a fact for the brain, never
        # words to read out. The brain phrases its own
        # gentleness in its own words. Empty when there is no
        # signal. Guarded, like the rest of this block.
        try:
            from tools import care as _caremod
            _care_line = _caremod.care_line(text)
        except Exception:
            _care_line = ""
        # Shared moments (V40.10, human-like idea 5): the
        # most recent shared story, as one "remember when..."
        # line — so Wren can bring up something it did with
        # Bunny, in its own words. Empty when there is no
        # shared moment yet. Guarded, like the rest of this
        # block.
        try:
            from tools import shared_moments as _smmod
            _story_line = _smmod.story_line(
                base=_tree_base(paths))
        except Exception:
            _story_line = ""
        # User model (Nov 21, deeper understanding, direction
        # 1): relationships + past corrections, assembled from
        # the people book and the corrections log — the parts
        # of what Wren knows about the owner that the profile,
        # standing-likes and trust blocks do not already carry.
        # Empty when there is nothing to say. Guarded.
        try:
            _user_model_block = tiersmod.build_user_model_block(
                people, log, tier=_tier, store=store)
        except Exception:
            _user_model_block = ""
        # Capability list (audit gap 2): the same injection the
        # CLI talk path runs (see main.py) — the brain reads its
        # own switches from the live switch list.
        try:
            _caps = capmod.build_capabilities_summary(
                switches_info.read_switches(paths.get("switches")),
                compact=(_tier == "low"),
                relationship_base=_tree_base(paths))
        except Exception:
            _caps = None
        # Standing likes (Nov 15, Stage 2): what she has
        # taught Wren to remember ("always use Firefox",
        # "when I say look it up, use this site", "later
        # means 2 hours") rides in the brain's prompt, so a
        # preference reaches turns no door claims too. Empty
        # when she has taught nothing.
        try:
            from tools import preferences as _prefsmod
            _prefs_block = _prefsmod.preferences_block(
                base=_tree_base(paths))
        except Exception:
            _prefs_block = ""
        # Trust (Nov 15): who is safe and who is not rides in
        # the brain's prompt beside the standing likes, so the
        # brain knows without being told again.
        try:
            from tools import trust as _trustmod
            _trust_block = _trustmod.trust_block(
                base=_tree_base(paths))
        except Exception:
            _trust_block = ""
        _kernel = personamod.build_prompt(tier=_tier, capabilities=_caps,
                                          style=_style,
                                          app_name=fm.app_name(store),
                                          nickname=fm.app_nickname(store))
        prompt = _kernel + ("\n\n" + _profile_block if _profile_block else "") + ("\n\n" + _situation_block if _situation_block else "") + ("\n\n" + _day_ahead if _day_ahead else "") + ("\n\n" + _care_line if _care_line else "") + ("\n\n" + _story_line if _story_line else "") + ("\n\n" + _user_model_block if _user_model_block else "") + ("\n\n" + _prefs_block if _prefs_block else "") + ("\n\n" + _trust_block if _trust_block else "") + "\n\n" + prompt
    except Exception:
        pass
    _save_last_cited(used_ids, paths.get("last_cited"))
    # Attachments (V26): a file posted with this turn, or a
    # follow-up plainly about the last one — its contents ride
    # in the brain's prompt, so the reply can answer about it.
    # Added here, after every other prompt block, so nothing
    # rebuilds the prompt over it.
    try:
        from tools import chat_attach as _attachmod
        _att_ctx = _attachmod.attachment_context(
            attachments=attachments, text=text)
    except Exception:
        _att_ctx = ""
    if _att_ctx:
        prompt = _att_ctx + "\n\n" + prompt
    reply_text = ""
    # Multi-part record for the run log (fixer #6): set where
    # the generation result is in scope, read where the helper
    # row is logged. None for a single-shot reply or a rule
    # reply.
    reply_legs = None
    rule_only = False
    stopped = False
    generation_error = None
    prompt_chars = 0
    noted = []
    model_name = r.get("model")
    # Do-channel observation (V36): something the do-channel
    # just did for this turn rides in the talk prompt, so the
    # (ungrammared) talk reply reports it in its own words.
    # The stash is keyed by the turn text — a stash from a
    # turn that never reaches here is dropped, never leaked
    # into a later turn. Same as the CLI talk path (main.py).
    try:
        from tools import do_channel as _domod
        _do_obs, _do_action, _do_ok = \
            _domod.take_observation_with_action(text)
    except Exception:
        _do_obs = None
        _do_action = None
        _do_ok = False
    if _do_obs:
        prompt = ("Something I just did for this turn:\n" + _do_obs
                  + "\n\n" + prompt)
    # What am I doing? (V40.7 Slice 3, item G): the activity
    # facts stashed when the question was detected ride in
    # the talk prompt, so the brain answers in its own words
    # from real state — a running job with steps done/left,
    # or "idle" when nothing is running. The stash is keyed
    # by the turn text, so a stash from a turn that never
    # reaches here is dropped, never leaked into a later turn.
    try:
        from tools import activity as _actmod
        _act_prompt = _actmod.take_for_turn(text)
    except Exception:
        _act_prompt = None
    if _act_prompt:
        prompt = _act_prompt + "\n\n" + prompt
    # Guard firing log (Nov 29): runs/guard-firings.jsonl under
    # this turn's tree (the temp base in tests, the live tree in
    # production) — one JSON line per firing, so a live run can
    # prove the guard fired.
    try:
        _gb = _tree_base(paths)
        _guard_log = str((Path(_gb) if _gb else BASE)
                         / "runs" / "guard-firings.jsonl")
    except Exception:
        _guard_log = None
    if r.get("model"):
        try:
            # Replying to someone by name (V40.7): the room
            # answer names its author, and the name belongs
            # INSIDE the reply as part of a sentence ("Bunny,
            # I like that") — never as a "To Bunny:" label.
            # The instruction rides the prompt here, last, so
            # no prompt block rebuilds over it.
            _reply_name = (reply_to_name or "").strip()
            if _reply_name:
                prompt = (
                    "You are answering %s, who just spoke to you. "
                    "Address them by name naturally inside your "
                    "reply, as part of a sentence — never as a "
                    "'To %s:' label or header.\n\n%s"
                    % (_reply_name, _reply_name, prompt))
            # Message delivery (V40.10): undelivered messages
            # for the person speaking (or being answered), and
            # for the owner at conversation start, go at the TOP
            # of the brain's prompt — prepended last, so no
            # later block rebuilds over them, and never through
            # general retrieval (which leaked Violet's message
            # to Sam in the Dec 7 test). The shown entries are
            # settled against the reply below, once it is final.
            try:
                from tools import message_delivery as _mdmod
                _delivery_block, _delivery_shown = \
                    _mdmod.delivery_for_turn(
                        text, speaker_name=_trust_speaker,
                        speaker_is_owner=(_speaker == "owner"),
                        base=_tree_base(paths),
                        owner_names=speakermod.owner_names(people),
                        reply_to_name=_reply_name)
            except Exception:
                _delivery_block, _delivery_shown = "", []
            if _delivery_block:
                prompt = _delivery_block + "\n\n" + prompt
            # Already-did-it door (V40.10): has Wren already done
            # this same thing, for this same person, in this same
            # situation, inside the hour, and did it work? Then
            # the brain gets the fact (1 line, stashed at the
            # top of the prompt) and phrases the answer in its
            # own words — "I already did that" — instead of
            # doing it again. An uncertain match is phrased as
            # a question, so the brain asks rather than assumes.
            # An explicit redo ("do it again", "again", "one
            # more time") bypasses the door entirely: the owner
            # is the authority on whether it counts. The door
            # is a prompt fact, never a refusal — the brain
            # still answers. Owner turns only: a guest's repeat
            # is a different person's request.
            if _speaker == "owner":
                try:
                    from tools import action_ledger as _ledgermod
                    _redo = bool(
                        re.search(
                            r"\b(do it again|again|one more time|"
                            r"redo|repeat (that|it|that one))\b",
                            text, re.I))
                    _status, _entry = _ledgermod.already_did(
                        base=_tree_base(paths), action=text,
                        canonical=text, for_whom="owner",
                        context=text, force=_redo)
                    if _status in ("match", "uncertain"):
                        _fact = _ledgermod.stash_fact(
                            _entry, uncertain=(_status == "uncertain"))
                        if _fact:
                            prompt = _fact + "\n\n" + prompt
                except Exception:
                    pass
            # No max_tokens cap here: the tier's full output
            # reserve applies, and a long answer that still hits
            # it is finished by the runner's continuation loop
            # (the merged text comes back whole). The old
            # max_tokens=200 cap cut long answers off at ~150
            # words before the reserve was ever reached.
            prompt_chars = len(prompt)
            g = brain.generate("chat", prompt, allow_request_split=True)
        except Exception as e:
            g = {"ok": False,
                 "error": "the brain call itself failed (%s)" % e}
        if g.get("ok"):
            # Identity guard (V37): the small brain sometimes
            # takes the owner's name as its own ("Hi, I'm
            # Bunny") — correct the self-claim to Wren's current
            # name before the reply is shown or saved. Inactive
            # when no owner name is known. Same guard as the CLI
            # talk path (main.py) and the voice reply
            # (tools/voice.py _brain_reply).
            try:
                from tools import identity_guard as _idguard
                _guarded, _fired = _idguard.guard_reply(
                    g["text"], fm.owner_name(people, store),
                    app_name=fm.app_name(store),
                    app_names=fm.app_names(store))
                if _fired:
                    g = dict(g, text=_guarded)
            except Exception:
                pass
            # Whether a lookup actually ran this turn (Nov 29,
            # hallucination fix): the do-channel action was
            # research AND it succeeded. A failed lookup grounds
            # nothing — the brain was told it failed.
            _lookup_ran = bool(_do_action == "research" and _do_ok)
            _lookup_text = _do_obs if _lookup_ran else None
            # Mechanical ungrounded-specifics guard (Nov 29,
            # lever 3, 1st pass): a specific time/date/title
            # with no grounding anywhere in this turn, or a
            # lookup-claim when no lookup ran, is replaced with
            # a plain "I don't know" before the reply is shown
            # or saved. The grounded set is the owner's words
            # plus the prompt the brain was given (memory,
            # identity, project note, today) and the lookup
            # result when a lookup ran. A check that errors
            # leaves the reply exactly as the brain wrote it.
            try:
                _guarded2, _fired2, _findings2 = \
                    _idguard.guard_ungrounded(
                        g["text"], text, [prompt],
                        _lookup_ran, lookup_text=_lookup_text,
                        log_path=_guard_log)
                if _fired2:
                    g = dict(g, text=_guarded2)
            except Exception:
                pass
            # Checker-gated self-reflection (Nov 21, direction
            # 5): the reply's claims about the owner, checked
            # against live memory rows — one re-prompt at most,
            # then a plain fallback that quotes the memory row.
            # Owner turns only: a guest's "you like X" is about
            # the guest, not the owner, so the checker must
            # never correct it from the owner's rows.
            if _speaker == "owner":
                try:
                    _reflected, _did_reflect = \
                        _idguard.reflect_reply(
                            g["text"], prompt, store, people,
                            lambda p: brain.generate(
                                "chat", p,
                                allow_request_split=True),
                            speaker_name=fm.owner_name(
                                people, store),
                            lookup_text=_lookup_text,
                            grounded_texts=[prompt],
                            user_text=text)
                    if _did_reflect:
                        g = dict(g, text=_reflected)
                except Exception:
                    pass
            # Identity-only reply check (Fix A, Nov 22): the
            # small brain sometimes answers a task request with
            # only an identity statement ("I AM WREN") instead
            # of doing the task — re-prompt once, then a plain
            # clarifying question. Never fires when the owner
            # asked who Wren is, or on a reply that actually
            # answers. Same place as the name guard and the
            # checker-gated reflection; same shape as the CLI
            # talk path (main.py).
            try:
                _identity_fixed, _did_fix_identity = \
                    _idguard.reflect_identity_only(
                        g["text"], prompt, text,
                        lambda p: brain.generate(
                            "chat", p,
                            allow_request_split=True),
                        app_names=fm.app_names(store))
                if _did_fix_identity:
                    g = dict(g, text=_identity_fixed)
            except Exception:
                pass
            # Unasked identity strip (Nov 24): an identity line
            # tacked onto a real answer ("I am Wren. Your files
            # look fine.") slips past the identity-only check —
            # strip a leading or trailing identity-only (or
            # filler-only) sentence when the owner did not ask
            # who Wren is. Never fires when asked, never strips
            # a sentence that carries content. Same place as the
            # CLI talk path (main.py).
            try:
                _stripped, _did_strip = \
                    _idguard.strip_unasked_identity(
                        g["text"], text,
                        app_names=fm.app_names(store))
                if _did_strip:
                    g = dict(g, text=_stripped)
            except Exception:
                pass
            # Mechanical guard, 2nd pass (Nov 29): the checker
            # re-prompt above can invent a fresh specific, so
            # the guard runs once more on the final text. Same
            # grounded set as the 1st pass.
            try:
                _guarded3, _fired3, _findings3 = \
                    _idguard.guard_ungrounded(
                        g["text"], text, [prompt],
                        _lookup_ran, lookup_text=_lookup_text,
                        log_path=_guard_log)
                if _fired3:
                    g = dict(g, text=_guarded3)
            except Exception:
                pass
            # Same automatic note update as the CLI talk path:
            # trailing NOTE: / QUESTION: lines are split off,
            # grounded ones written to the project note, and the
            # clean reply is what is shown and saved. Then the
            # separate extraction pass (V10): a short constrained
            # call on the smallest brain, after the reply, for
            # decisions the reply's own NOTE: lines missed. Its
            # items ride in `noted` so the Chat tab shows one
            # confirmation each, and a decision found by both
            # paths is listed once.
            try:
                reply_text, noted = projectmod.apply_note_updates(
                    text, g["text"])
            except Exception:
                reply_text, noted = g["text"], []
            try:
                if switches_info.read_switches(
                        paths.get("switches")).get(
                        "project_note_extract") and \
                        projectmod.current_slug():
                    try:
                        _title = (projectmod.load_note().get("title")
                                  or "")
                    except Exception:
                        _title = ""
                    _extracted = note_extract.extract_updates(
                        text, reply_text, _title)
                    _written2 = projectmod.write_note_updates(
                        text, _extracted)
                    _seen = {(k, t) for k, t in noted}
                    noted = noted + [(k, t) for k, t in _written2
                                     if (k, t) not in _seen]
            except Exception:
                pass
            for rid in used_ids:
                try:
                    fm.note_recall(store, rid, profile, date=day)
                except Exception:
                    pass
            _save_all()
            if g.get("continuations_used"):
                reply_legs = {
                    "count": len(g.get("leg_sizes") or []),
                    "chars": list(g.get("leg_sizes") or []),
                }
            if g.get("truncated") and not g.get("ran_out_of_room"):
                reply_text += ("\nThe reply hit the output limit and "
                               "may be incomplete.")
            # Message delivery (V40.10): settle the messages
            # shown in this turn's prompt against the final
            # reply — said it means delivered (once-only,
            # ledgered); a plain refusal to pass it on means
            # declined, with the reason from the reply itself;
            # anything else stays waiting.
            try:
                from tools import message_delivery as _mdmod
                _mdmod.settle_after_reply(
                    reply_text, _delivery_shown,
                    base=_tree_base(paths))
            except Exception:
                pass
        elif g.get("stopped"):
            # Stopped, not failed: the partial reply is thrown
            # away, nothing is faked, and the owner just talks
            # again — the words are already saved.
            from tools import runner as _runner
            reply_text = _runner.STOPPED_TEXT
            stopped = True
        else:
            # Plain human wording (V40.7): no model name, no
            # error code, no raw error text.
            generation_error = str(g.get("error") or "generation failed")
            reply_text = ("The brain could not answer that — "
                          "something went wrong on my side. Your "
                          "words are already saved in memory, "
                          "nothing was lost. Say it again to try "
                          "again.")
            rule_only = True
    else:
        # No brain loaded: the plain message, in the chat, with
        # no brackets and no parroting of the owner's words
        # (V40.7).
        reply_text = NO_BRAIN_MESSAGE
        rule_only = True
    if not (reply_text or "").strip():
        # The brain gave back nothing: one attempt at a fallback
        # phrased by the brain itself, in its own words — or
        # silence, when the brain has nothing to say (V40.7).
        # No fixed fallback string anywhere on this path.
        try:
            reply_text = brain_fallback_reply()
        except Exception:
            reply_text = ""
    if reply_text:
        # Proactive learning (2026-11-09, all builds; V37, no
        # canned replies): the offer to look something up or be
        # taught is the BRAIN's own words now, taught in the
        # talk prompt (capabilities WHEN_TO_USE) — offer_to_learn
        # is a pass-through that returns the reply unchanged and
        # appends nothing. The call stays so both talk paths keep
        # one place for the learn-offer behaviour.
        from tools import learn as learnmod
        reply_text = learnmod.offer_to_learn(reply_text, surface="gui")
        # Middle-way forget fix (2026-11-12): a held-back
        # re-learn asks her in the chat reply, in plain words —
        # naming the topic, never the forgotten fact.
        if learned.get("ask_back"):
            reply_text = reply_text + " " + learned["ask_back"]
        # Deterministic letter provenance (V22 re-test, Nov 13):
        # the model does not reliably say a letter-learned fact
        # came from a letter, so the reply itself says so — but
        # only when a letter row was actually used (the helper
        # checks the content overlap), and only on a model reply:
        # rule-only and stopped replies never reach this line.
        if not rule_only and not stopped:
            reply_text = fm.append_letter_provenance(
                reply_text, letter_rows,
                owner=fm.owner_name(people, store))
            # No run-a-script markers here, on purpose: a line
            # in the brain's reply must never trigger a script
            # run on its own. Scripts run only from an approved
            # plan step or an explicit owner command.
        _log_chat("helper", reply_text, paths.get("chat_log"),
                  legs=reply_legs)
    # V33 wonder retirement: a brain that loaded and answered
    # closes the brain-pick loop — the wonder about it is stale
    # from this turn on. It is retired BEFORE the next curiosity
    # is offered below, so the same question never shows again
    # on the turn that proves the brain works. Never breaks the
    # turn: a real model answer (not rule-only, not stopped) is
    # the proof, and any failure here is swallowed.
    if model_name and not rule_only and not stopped:
        try:
            curiosity.resolve_open_loop(
                curiosity.BRAIN_PICK_MATCH,
                "A brain is loaded and answering.",
                path=paths.get("curiosities"),
                memory_path=paths.get("memory"),
                store=store, store_path=paths.get("store"))
        except Exception:
            pass
    try:
        cur = curiosity.next_curiosity(path=paths.get("curiosities"))
    except Exception:
        cur = None
    if cur:
        # The offered curiosity is Wren speaking to the owner,
        # so the BRAIN asks it, in its own words (V40.7) — the
        # row supplies the topic/fact, not the sentence. The
        # brain's words are the chat row (gui/app.py _send_chat
        # appends cur["spoken"]), and the row is marked asked
        # only when the brain actually said something — a
        # silence leaves the curiosity to be offered again.
        _spoken = ""
        try:
            _topic = (cur.get("topic") or "").strip()
            _spark = (cur.get("spark") or cur.get("question")
                      or "").strip()
            _facts = _topic
            if _spark and _spark.lower() not in _topic.lower():
                _facts = "%s — %s" % (_topic, _spark)
            _spoken = phrase_in_own_words("curiosity", _facts)
        except Exception:
            _spoken = ""
        if _spoken:
            _log_chat("helper", _spoken, paths.get("chat_log"))
            # V33: a spoken wonder is never offered again — mark
            # it asked so next_curiosity() skips it next turn.
            # The row stays open, so the owner can still answer
            # it later.
            try:
                curiosity.mark_asked(cur.get("id"),
                                     path=paths.get("curiosities"))
            except Exception:
                pass
            cur = dict(cur)
            cur["spoken"] = _spoken
        else:
            cur = None
    _soak_after_turn(text, learned.get("stored") is not None, day, paths)
    # Mem0-style memory (V40.7 Slice 3, item H): after the
    # reply, in a daemon thread — never in the reply path.
    # The gate stops chit-chat before any extraction, and the
    # extraction itself is rule-based (no model call, so the
    # thread never contends with the talk brain). Owner turns
    # only, memory_write on only.
    try:
        if _speaker == "owner" and _sw.get("memory_write", True):
            from tools import memory_extract as _mxmod
            _mxmod.schedule_after_reply(
                text, store_path=paths.get("store"),
                base=_tree_base(paths))
    except Exception:
        pass
    if profile.get("words"):
        try:
            fm.save_profile(profile, paths.get("profile"))
        except OSError:
            pass
    # Situation model (Phase 2 fix round, D18): a plain brain turn
    # recorded nothing, so "what" went stale after any brain turn
    # — a "what did I just ask" question then answered the last
    # DOOR turn instead of the last turn. Record this completed
    # turn, on the same proof as the wonder retirement (a real
    # model answer, not rule-only, not stopped); a turn already
    # recorded by a door or a do-channel action is left alone.
    if model_name and not rule_only and not stopped and reply_text:
        try:
            from tools import dialogue_state as _dsmod
            _dsmod.record_talk_turn(
                text, reply_text, base=_tree_base(paths))
        except Exception:
            pass
        # Action ledger (V40.10): the same proof — a real model
        # answer is one thing Wren did, so the already-did-it
        # door can match a repeat of the same ask later. One
        # record per reply; the request text is the context, so
        # it matches the do-channel writer's context for the
        # same ask. Rule-only and stopped replies record
        # nothing — Wren did not answer.
        try:
            from tools import action_ledger as _ledgermod
            _ledgermod.record(
                base=_tree_base(paths), action="talk reply",
                canonical=reply_text, said=reply_text, did="spoke",
                for_whom="owner" if _speaker == "owner"
                else (_trust_speaker or "room"),
                context=text, source="asked", outcome="ok")
        except Exception:
            pass
    return {"ok": generation_error is None, "reply": reply_text, "rule_only": rule_only,
            "model": model_name, "curiosity": cur, "correction": False,
            "stopped": stopped, "noted": noted, "error": generation_error,
            "prompt_chars": prompt_chars}
