#!/usr/bin/env python3
"""Wren — starter CLI.
Usage: python3 main.py <status|check-tools|deps|tool|memory|talk|workbench> ...
Switches are enforced here, in one place: master OFF or
Master OFF blocks tools and memory writes, plainly.
"""
import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

# Version title. Bunny's rule (2026-11-07): every Wren build is titled
# "WREN Vn pc" -- bump the number on every new build (V1, V2, ...).
VERSION = "Wren V40.10"
from tools import brain, chemistry, engineering, physics, security, workbench
from tools import sdr as sdrmod
from tools import signals as sigmod
from tools import network as netmod
from tools import curiosity
from tools import dayreview
from tools import forever_memory as fm
from tools import vector_search as vs
from tools import reranker as rkmod
from tools import document_library as libmod
from tools import permissions as permmod
from tools import learn as learnmod
from tools import research as researchmod
from tools import needs as needsmod
from tools import schematics as schemmod
from tools import soak as soakmod
from tools import system_audio as sysaudio_mod
from tools import tasks as tasksmod
from tools import steps_engine as stepsmod
from tools import tracker as trackermod
from tools import work_backup as backupmod
from tools import watch_learn as watchmod
from tools import project_note as projectmod
from tools import history_search
from tools import note_extract


def load(name):
    """Read a small JSON file from self/. Missing or unreadable
    -> None (the caller falls back to defaults). A corrupt file
    is said plainly once per run and left alone — never deleted."""
    try:
        data = json.loads((BASE / "self" / name).read_text())
    except FileNotFoundError:
        return None
    except (ValueError, OSError) as e:
        if name not in _LOAD_WARNED:
            _LOAD_WARNED.add(name)
            print(f"I could not read self/{name} ({e}) — using the "
                  f"defaults for it. The file was left alone, "
                  f"nothing was deleted.")
        return None
    return data if isinstance(data, dict) else None


_LOAD_WARNED = set()


def save(name, data):
    """Write a small JSON file in self/, atomically."""
    from tools import safe_io

    safe_io.atomic_write_json(BASE / "self" / name, data)


# Switch defaults when self/switches.json is missing or unreadable:
# master on, tools on, everything that writes or reaches out off
# unless the file says otherwise.
_DEFAULT_SWITCHES = {
    "master": True, "network": False,
    "security": True, "soak_digest": False, "tools": True,
    "system_audio": False,
    # --- tracker + backups (V6): local-only, on by default ---
    "reminders": True, "auto_backup": True,
    # --- project-note extraction (V12, parity G1): the second
    # generation that reads a project turn and files its decisions
    # in the project note. OFF by default, like the other three
    # builds — without this switch the extraction ran on every
    # project turn with no way to turn it off.
    "project_note_extract": False,
    # --- watch & learn (V6): a watching capability. NO SWITCH
    # (Bunny, 2026-11-09 ~21:20 CST, all builds ~21:30) — the
    # owner's explicit ask ("watch record <name>", or the GUI's
    # "Watch me do this" button) is the gate; master still blocks.
    "voice": False, "duplex_listening": False,
    # --- voice separation (ported from Neuro Sentin PC 2026-11-09):
    # telling voices apart live as Guest Voice 1/2/3, session-only,
    # forgotten when the session ends. Off by default; needs
    # sherpa-onnx + the TitaNet-small model file in models/.
    "voice_session": False,
    # --- watch and listen to the screen with me (V28, Bunny
    # Nov 16 ~00:27 CST, her words): the screen-listening mode.
    # ON = the echo canceller is off for the microphone and the
    # PC's own sound is listened to as well. OFF = the canceller
    # is on and only her voice is heard, kept separate. Default
    # OFF. The Master switch stops the whole mode; voice_session
    # still gates listening overall.
    "watch_and_listen": False,
    # --- save pictures Wren wants to remember (V40.10, Bunny
    # Dec 7 ~22:37 CST): Wren can save a picture of the screen
    # or the camera when it (or the owner) decides it is worth
    # remembering, with a label saying why. Deliberate saves
    # only — never continuous recording. Default OFF.
    "save_pictures": False,
    # --- stream replies (V40.10): "auto" (default) / "on" /
    # "off" — a stored string, not a checkbox switch (see
    # gui/switches_info.py).
    "stream_replies": "auto",
    # --- initiative (V40.10): Wren acts on its own ideas.
    # Default OFF.
    "initiative": False,
    # --- reach out (V40.10): Wren contacts people on its own
    # initiative. Default OFF.
    "reach_out": False,
    # --- money actions (V40.10, real-companion rule, Bunny
    # Dec 7 ~23:22 CST): Wren can control money and financial
    # stuff when Bunny asks. Default OFF.
    "money_actions": False,
    # --- avatar (V5 base, avatar worker) ---
    "avatar": True, "avatar_motion": True, "avatar_size": "half",
    # --- avatar variant (V37): "new" (default) or "signal" —
    # a stored string set by the Chat-tab Original/New row,
    # like avatar_size (see gui/switches_info.py).
    "avatar_variant": "new",
    # --- hands-free (V5 base, hands-free worker) ---
    "handsfree": False, "handsfree_mode": "5s",
    # --- model slots (V5, slots worker): generation slots, off ---
    "music_gen": False, "image_gen": False,
    # --- V15 parity switches (2026-11-10): each arrives with its
    # feature; the pure-switch remainder defaults preserve the
    # behaviour the owner already has, and give her an off switch
    # for it. web defaults ON because the network switch is the
    # real gate (network is OFF by default); memory_write /
    # memory_recall / files / workbench default ON because that
    # is how the app already behaves — the switches let her turn
    # them off, they do not silently take anything away. Two
    # switches were removed 2026-11-14 because nothing ever
    # read them: mic (the voice switch is the only gate on
    # listening) and avatar_pieces (the avatar switch turns the
    # whole avatar on and off).
    "proactive_think_speak": False, "alive_mode": False,
    "longrun_autonomous": False, "morning_briefing": False,
    # Reasoner is observational only in ADVISORY; default OFF.
    "reasoning_mode": "OFF",
    "skill_learning": False, "workbench": True,
    # --- teach-me mode (Bunny, Nov 13 ~16:56 CST): guided
    # lessons — show it, it repeats back, it practices while
    # you watch, it proves it with one clean run before the
    # lesson is saved. Default OFF: a lesson records what you
    # do and replays it, so the switch is genuinely needed.
    # The Master switch stops every lesson at once.
    "teach_me": False,
    # --- ML training (Stage 2, Nov 15): LoRA/QLoRA
    # fine-tuning, DPO, adapter training. Static default OFF —
    # the effective default is hardware-dependent (ON where the
    # machine is capable, OFF where it is not); switches()
    # below honours tools/ml_tiering like the GUI reader, and
    # the gate always wins.
    "ml_training": False,
    "screen": False, "vision_builtin": True, "vision_vlm": False,
    "camera": False, "look_and_talk": False,
    # --- vision mode (Nov 28, V40.2 — real-time vision): a
    # stored string, not a switch — "pictures" or "realtime".
    # Mirrors gui/switches_info._DEFAULTS (see
    # test_gui_defaults_match_main_defaults in
    # tests/test_capabilities.py).
    "vision_mode": "pictures",
    # --- eyes-free mode (Stage 2 S0): one switch that turns on
    # screen watch, look-and-talk and spoken replies together, so
    # the app can be used without looking at the screen. Default
    # OFF. It ORs into the three gates (see tools/switches.py);
    # The Master switch still stops all of it. It does not drive
    # anything by itself — NVDA actions live in tools/nvda.py
    # (Stage 3 S3-8): read-only first, actions per-app opt-in,
    # keyboard navigation keys only.
    "eyes_free": False,
    "people_tracker": False,
    "watch_play": False, "two_model": False,
    # --- parallel mode (Stage 3 S3-6, decision 38, Bunny
    # Nov 12 ~04:24 CST: "One switch for each and a master
    # all on for that mode"): one switch per capability
    # (listen, watch, respond, act) + ONE master all-on
    # switch for the mode. ALL default OFF. "Together"
    # requires two_model ON + the relevant capability
    # switch(es) + the RAM gate saying all three brains fit.
    # The Master switch stops all of them. The three-brain runner
    # (tools/parallel_brains.py, Nov 13) runs on these
    # switches: three brains at once when the RAM gate
    # allows, one at a time otherwise.
    "parallel_listen": False, "parallel_watch": False,
    "parallel_respond": False, "parallel_act": False,
    "parallel_all": False,
    "web": True, "memory_write": True,
    "memory_recall": True, "files": True,
    # --- steps engine (Stage 1, automation): the master + the
    # per-capability switches. ALL default OFF; the Master switch
    # stops all of them. App control, attended form, IS built (Stage 3
    # S3-4, tools/desktop.py) — the ladder, gated on this switch
    # + the S3-0 allowlist + plan approval + read-back. Unsupervised
    # desktop control is not built and gets no switch.
    "automation": False, "browser_control": False,
    "app_control": False, "background_jobs": False,
    # --- Unattended access (Stage 5, pulled forward
    # 2026-11-11 — Bunny: "build the unattended switch now"):
    # when ON, any named job type runs without asking — costly
    # and non-costly alike, including buying, posting, sending,
    # logging in, deleting, and moving money (decision 10),
    # earned or not (Bunny, Nov 11 ~23:57 CST — the earning
    # gate was removed). A bare action with no job type still
    # asks. Default OFF. It turns off the *asking*, never the
    # gate: master / automation still deny. The
    # old deny-always wall is gone (Nov 24, owner order). With
    # OFF every job asks exactly as before. The job-trust
    # record (10 clean runs, decision 6) is still kept, for
    # report sampling — it just does not gate any more.
    "unattended": False,
    # --- Discord text (Stage 2, S4): Wren joins one Discord
    # server, one text channel, as its own bot account.
    # Default OFF: reading a channel and replying in it are
    # real contact with other people, so the switch is
    # genuinely needed, not decoration. The replying half
    # also rides the S1 permission gate (the standing scope
    # "reply in one Discord channel" grants nothing until
    # its channel is named) and the S3 decider.
    "discord_text": False,
    # --- Telegram text (Stage 5, S4): Wren joins one Telegram
    # chat, as its own bot account. Default OFF: reading a chat
    # and replying in it are real contact with other people, so
    # the switch is genuinely needed, not decoration. The
    # replying half also rides the S1 permission gate (the
    # standing scope "reply in one Telegram chat" grants
    # nothing until its chat is named) and the S3 decider.
    # Telegram is text only — no voice half here — and it is
    # separately off from Discord text. The switch stays OFF
    # until the owner names the chat and reviews the read-only
    # log; that review is the channel's first proof.
    "telegram_text": False,
    # --- Remote access (Stage 5, S5): the phone messages Wren
    # and it runs things on the home PC, over the Tailscale
    # mesh only, token-authenticated, with every trigger
    # logged. Default OFF: a remote trigger runs a job on
    # her PC from her phone, so the switch is genuinely
    # needed. The endpoint listens only when this switch AND
    # the master AND the automation switch are all ON, and
    # the master switch kills the listener itself. Remote
    # never invents work (an approved job of the named type
    # must exist) and the earning level is a record, never
    # a gate. The trigger also rides the S1 gate with the
    # job type named.
    "remote_access": False,
    # --- Knowledge graph over documents (Stage 4, S3): the
    # link-walked "what do we know about X across all my
    # files?" leg, and extraction at ingest. Default OFF:
    # nothing is extracted until she turns the leg on, so the
    # graph file does not grow behind her back. With it OFF,
    # Ask-my-files answers exactly as it does today.
    "knowledge_graph": False,
    # --- Radicale (Stage 4, S6): Wren's reads and writes to
    # the own calendar + contacts server. Default OFF: sync
    # copies her calendar onto another machine (the server),
    # so the switch is genuinely needed. The local .ics half
    # has no switch and is unaffected; the server running is
    # an OS-service matter, not an app switch.
    "radicale": False,
    # --- Blind modes (Stage 2, S5): read this / read this page
    # / find that / barcode / colours and light — deterministic
    # modes a blind person can trust, because they never guess:
    # every word carries its tesseract confidence, low words
    # are spelled out, and a page too unclear to trust is
    # refused whole. Default OFF: reading pictures for the
    # owner is a real sense, so the switch is genuinely needed.
    # The Master switch stops it (tools/switches.py).
    "blind_modes": False,
    # --- memory re-ranker (Stage 1, memory storage move): the
    # MiniLM cross-encoder re-reads the shortlist after the
    # fused order and reorders it — it never gates, and a
    # missing/failing re-ranker leaves the fused order exactly
    # as it was. No switch (Bunny, Nov 11 ~23:55 CST: memory
    # stuff always works, no switches) — memory search always
    # re-ranks when the model file is there.
    # --- memory graph (Stage 2 S7): nodes + edges over the
    # memory rows, Personalized PageRank as a third retrieval
    # list, and entity resolution that asks instead of
    # guessing. No switch (Bunny, Nov 11 ~23:55 CST: memory
    # stuff always works, no switches) — the graph leg is
    # always on: search runs with the map, and people
    # questions answer from it.
    # --- Sync (Stage 2, S8): Syncthing over Tailscale, Wren's
    # plain-file folders only (tasks.md, projects/, self/).
    # Default OFF: syncing copies her files onto another
    # machine, so the switch is genuinely needed, not
    # decoration. Off means nothing is synced and no conflict
    # is resolved. The Syncthing install itself (on her PC and
    # her phone) is NOT a code change — the `sync config`
    # command generates the config to copy onto them. The hub
    # rule (PC always on, PC wins its own files, phone edits
    # kept as a dated append) assumes the T430 is actually
    # always on — plan Q12, still open.
    "sync": False,
    # --- Ask my files (Stage 1, automation): the document
    # library. Default OFF: indexing reads the owner's files,
    # so the switch is genuinely needed, not decoration.
    # Whole-drive file-manager access is a SEPARATE switch,
    # default OFF, and is not built here — the library only
    # ever walks the folders the owner picks.
    "ask_my_files": False,
    # --- two-model thinker slot: "" = the smallest other loaded
    # slot; a model file name picks that exact model.
    "thinker_model": "",
}


def switches():
    data = load("switches.json")
    merged = dict(_DEFAULT_SWITCHES)
    if isinstance(data, dict):
        merged.update(data)
    # ML training has its own reader (see gui/switches_info):
    # the stored value, else the hardware default, gate wins.
    try:
        from tools import ml_tiering
        merged["ml_training"] = ml_tiering.ml_training_enabled(
            switches_path=str(BASE / "self" / "switches.json"))
    except Exception:
        pass
    return merged


def _try_save(call, what):
    """Run a save, saying plainly when it fails instead of
    crashing. Returns True when the save worked. (The save
    functions themselves already print the plain reason for an
    OSError, so that case is not printed twice.)"""
    try:
        call()
        return True
    except OSError:
        return False
    except Exception as e:
        print(f"I could not save {what} ({e}) — the previous file "
              f"is unchanged, nothing was lost.")
        return False


def blocked():
    s = switches()
    if not s.get("master"):
        return "Master switch is OFF — tools are off."
    return None


def _today():
    import datetime
    return datetime.date.today().isoformat()


def _log_chat(speaker, text, project=None, legs=None):
    """Append one turn to runs/chat.jsonl (the end-of-day review reads it).

    A failed append is said plainly and never stops the turn: the
    turn is still in memory for this conversation. When project is
    given (the current project's slug), the row carries it, so the
    review can group the day's turns by project. legs, when given,
    is the multi-part record for a helper reply that was finished
    across continuation passes (fixer #6): {"count": legs, "chars":
    [chars per leg]} — only ever on helper rows, only when the
    reply actually ran continuations. The review and the history
    search read only date/speaker/text/project, so the extra key
    is inert to them; it exists so a later check can see how an
    answer was built, not just what it said."""
    try:
        runs = BASE / "runs"
        runs.mkdir(exist_ok=True)
        rec = {"date": _today(), "speaker": speaker, "text": text}
        if project:
            rec["project"] = project
        if legs:
            rec["legs"] = legs
        with open(runs / "chat.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    except OSError as e:
        print(f"I could not write that turn to the chat log ({e}) — "
              f"the turn itself is still here in this conversation.")
        return None


def _load_last_cited():
    """Memory ids cited in the last reply (for bare 'that's wrong')."""
    try:
        ids = json.loads((BASE / "runs" / "last_cited.json").read_text())["ids"]
        return [int(i) for i in ids] if isinstance(ids, list) else []
    except Exception:
        return []


def _save_last_cited(ids):
    """Persist the ids cited in the last reply. A failed save is
    said plainly and never stops the reply — the next 'that's
    wrong' just has nothing to point at."""
    def _write():
        (BASE / "runs").mkdir(exist_ok=True)
        from tools import safe_io

        safe_io.atomic_write_json(
            BASE / "runs" / "last_cited.json", {"ids": list(ids)})

    _try_save(_write, "the list of memories cited in the last reply")


def cmd_status(_a):
    s = switches()
    st = brain.status()
    print(f"Wren ({VERSION})")
    print(f"master={s['master']} tools={s['tools']} security={s['security']} "
          f"network={s['network']} "
          f"soak_digest={s.get('soak_digest', False)} "
          f"system_audio={s.get('system_audio', False)} "
          f"voice={s.get('voice', False)} "
          f"duplex_listening={s.get('duplex_listening', False)}")
    print(f"hardware tier (from measured RAM): {st['hardware_tier']} "
          f"(RAM {st['system_ram_gb']:.1f} GB)" if st['system_ram_gb'] else
          f"hardware tier: {st['hardware_tier']} (RAM could not be measured)")
    for slot, r in st["slots"].items():
        if r["model"]:
            print(f"  {slot}: {r['model']} ({r['file']}), tier {r['tier']}, "
                  f"context {r['context']}, output reserve {r['output_reserve']}, "
                  f"prompt budget {r['prompt_budget']}")
        else:
            print(f"  {slot}: NO BRAIN LOADED — rule tools only")
    ol = st.get("ollama") or {}
    if ol.get("running"):
        print(f"  ollama: running at {ol.get('url')} "
              f"(version {ol.get('version') or 'unknown'}), models: "
              + (", ".join(ol.get("models") or []) or "(none installed)")
              + " — use with: brain generate --backend ollama")
    else:
        print(f"  ollama: not running ({ol.get('error') or 'no Ollama here'})")
    mm = st.get("multimodel") or {}
    if mm.get("error"):
        print(f"  multimodel: could not be checked ({mm['error']})")
    else:
        rep = mm.get("representative_pair") or {}
        print(f"  multimodel: {'ON' if mm.get('enabled') else 'OFF'} — "
              f"heavy tasks ({', '.join(mm.get('heavy_tasks') or [])}) "
              f"run through more than one model; everything else "
              f"runs single-model."
              + (f" This machine: {rep.get('mode', '?')} for design "
                 f"({rep.get('primary_model', '?')} + "
                 f"{rep.get('critic_model', '?')})."
                 if rep.get("primary_model") else
                 " No model on disk, so multi-model cannot run yet."))
    if fm.MEMORIES_DB_PATH.exists():
        print("memory store: self/memories.db (SQLite — migrated "
              "from JSON; self/memories.json stays as the backup)")
    else:
        print("memory file: self/memories.json (forever store)")
    return 0


def cmd_brain(a):
    b = blocked()
    if a.op in ("route", "generate", "vision") and b:
        print(b)
        return 1
    if a.op == "multimodel":
        if getattr(a, "on", False) or getattr(a, "off", False):
            if b:
                print(b)
                return 1
            r = brain.set_multimodel(bool(getattr(a, "on", False)))
            if r["ok"]:
                if r["multimodel"]:
                    print("Multi-model is ON — heavy tasks run through "
                          "more than one model; everything else stays "
                          "single-model and fast.")
                else:
                    print("Multi-model is OFF — every task runs "
                          "single-model, fast path.")
            else:
                print(r["error"])
            return 0 if r["ok"] else 1
        st = brain.multimodel_status()
        print(f"Multi-model: {'ON' if st['enabled'] else 'OFF'}")
        print("Heavy tasks (more than one model — primary answers, "
              "a second model critiques, the reply merges the "
              "critique): "
              + ", ".join(st["heavy_tasks"]))
        print("Everything else: single-model, fast path.")
        if st["system_ram_gb"]:
            print(f"This machine: {st['system_ram_gb']:.1f} GB RAM, "
                  f"tier {st['hardware_tier']}")
        rep = st.get("representative_pair") or {}
        if rep.get("primary_model"):
            print(f"Representative heavy task (design): primary "
                  f"{rep['primary_model']}, critic "
                  f"{rep['critic_model']}"
                  + (" — weak check: the same model re-reads its "
                     "own answer, because no second model file is "
                     "on disk." if rep.get("weak_check") else ""))
            print(f"  mode on this machine: {rep['mode']} — "
                  f"{rep.get('reason', '')}")
            if rep.get("primary_gb_estimated") is not None:
                print(f"  estimated resident RAM: primary "
                      f"{rep['primary_gb_estimated']} GB, critic "
                      f"{rep['critic_gb_estimated']} GB, total with "
                      f"headroom {rep['total_gb_estimated']} GB")
        elif rep.get("note"):
            print(f"  {rep['note']}")
        elif rep.get("error"):
            print(f"  {rep['error']}")
        loaded = st.get("loaded_now") or []
        if loaded:
            print("Loaded right now: "
                  + ", ".join(f"{s['model']} (port {s['port']})"
                              for s in loaded))
        else:
            print("Loaded right now: nothing — no server is running.")
        last = st.get("last_run") or {}
        if last:
            print(f"Last multi-model run: {last.get('task')} — "
                  f"{last.get('mode')}, primary "
                  f"{last.get('primary_model')}, critic "
                  f"{last.get('critic_model')}"
                  + (" — the critic found issues."
                     if last.get("critique_found_issues") else
                     " — the critic found nothing to correct.")
                  + (f" The critic pass failed at "
                     f"{last.get('stage_failed')}."
                     if last.get("stage_failed") else ""))
        return 0
    if a.op == "status":
        st = brain.status()
        print(json.dumps(st, indent=2, default=str))
        return 0
    if a.op == "list":
        for slot, chain in brain.CHAINS.items():
            print(f"{slot}: {' -> '.join(c[0] for c in chain)}")
        return 0
    if a.op == "route":
        print(json.dumps(brain.route(a.task), indent=2, default=str))
        return 0
    if a.op == "generate":
        r = brain.generate(a.task, a.text,
                           max_tokens=getattr(a, "max_tokens", None),
                           backend=getattr(a, "backend", "llama"),
                           ollama_model=getattr(a, "ollama_model", None),
                           force_single=getattr(a, "single", False),
                           reasoning=getattr(a, "reasoning", False))
        if r["ok"]:
            route = r['route']
            if route.get("backend") == "ollama":
                print(f"[model: {route['model']} via Ollama "
                      f"({route['status']})]")
            else:
                print(f"[model: {route['model']} "
                      f"({route['file']}), tier {route['tier']}, "
                      f"context {route['context']}, "
                      f"output reserve {route['output_reserve']}]")
            mm = r.get("multimodel") or {}
            if mm.get("mode") in ("together", "sequential"):
                print(f"[multi-model: {mm['mode']} — primary "
                      f"{mm['primary_model']}, critic "
                      f"{mm['critic_model']}"
                      + (" (weak check: same model re-read its own "
                         "answer)" if mm.get("weak_check") else "")
                      + f". {mm.get('reason', '')}]")
                if mm.get("critic_failed"):
                    print(f"[the critic pass failed "
                          f"({mm['critic_failed']}) — the answer "
                          f"below is unchecked.]")
                elif mm.get("critique_found_issues"):
                    print("[the critic found issues — they are "
                          "printed with the answer below.]")
            rec = r if r.get("reasoning") else None
            if isinstance(rec, dict):
                check = rec.get("check") or {}
                print(f"[reasoning: {len(rec.get('steps') or [])} "
                      f"steps ({rec.get('decomposed_by')}), "
                      f"reasoner {rec.get('reasoner_model')}, "
                      f"critic {rec.get('critic_model')}, check "
                      f"{check.get('verdict')}"
                      + (" — corrections applied"
                         if rec.get("corrections_applied") else "")
                      + "]")
            print(r["text"])
            if r.get("continuations_used"):
                print(f"[finished across "
                      f"{r['continuations_used']} continuation "
                      f"pass(es).]")
            if r.get("truncated") and not r.get("ran_out_of_room"):
                print("[NOTE: reply hit the output reserve and may be "
                      "incomplete — the rest was not guessed.]")
            if r.get("tokens_per_second"):
                print(f"[generation: {r['model_output_tokens']} tokens in "
                      f"{r['elapsed_seconds']}s "
                      f"({r['tokens_per_second']} tok/s, this machine, "
                      f"this run only)]")
        else:
            print(r["error"])
        return 0 if r["ok"] else 1
    if a.op == "vision":
        if not getattr(a, "image", None):
            print("vision needs --image <path to a local image file> "
                  "and --text <what to ask about it>.")
            return 2
        r = brain.generate_vision(a.text, a.image,
                                  max_tokens=getattr(a, "max_tokens", None))
        if r["ok"]:
            route = r['route']
            print(f"[vision model: {route['model']} ({route['file']}), "
                  f"mmproj {route.get('mmproj')}, image {a.image}]")
            print(r["text"])
            if r.get("truncated"):
                print("[NOTE: reply hit the output reserve and may be "
                      "incomplete — the rest was not guessed.]")
        else:
            print(r["error"])
        return 0 if r["ok"] else 1
    print("unknown brain operation (status | list | route | generate | "
          "vision | multimodel)")
    return 2


def cmd_slots(a):
    """slots list | status | load <slot> | release <slot> — the
    model slots tree (tools/slots.py). Gated by master like the
    other commands: a blocked run says so plainly
    and changes nothing."""
    b = blocked()
    if b:
        print(b)
        return 1
    from tools import slots as slotsmod
    if a.op == "list":
        print(slotsmod.format_slots_tree(slotsmod.list_slots()))
        return 0
    if a.op == "status":
        print(slotsmod.format_slots_summary(slotsmod.slots_summary()))
        return 0
    if a.op in ("load", "release"):
        if not getattr(a, "slot", None):
            print(f"slots {a.op} needs a slot — a number (1-8) or a "
                  f"name (brain, music, image, coder, signal, "
                  f"security, vision, reasoner).")
            return 2
        if a.op == "load":
            ok, detail = slotsmod.load_slot(a.slot)
        else:
            ok, detail = slotsmod.release_slot(a.slot)
        print(detail)
        return 0 if ok else 1
    print("unknown slots operation (list | status | load | release)")
    return 2


def cmd_parallel(a):
    """parallel status | run — three brains at once
    (tools/parallel_brains.py). `status` prints the shape in
    plain words: together or sequential, the reason, each
    brain's file and estimated RAM, which capabilities are
    on, and what is loaded right now. `run` takes one prompt
    per brain (up to three, assigned Brain 1, 2, 3 in order)
    and runs them at the same time when the shape allows it,
    printing the merged answer; on a weak machine the same
    prompts run one at a time on Brain 1 instead, and the
    reason says so. Master OFF refuse the
    run plainly."""
    from tools import parallel_brains as pbmod
    if a.op == "status":
        st = pbmod.status(switches())
        print(st["text"])
        return 0
    if a.op == "run":
        b = blocked()
        if b:
            print(b)
            return 1
        prompts = [t for t in (a.text or []) if str(t).strip()]
        if not prompts:
            print("parallel run needs at least one prompt — "
                  "give one per brain, up to three.")
            return 2
        tasks = [{"prompt": p} for p in prompts[:3]]
        out = pbmod.run_parallel(tasks, switches())
        print(out.get("text") or out.get("error")
              or "Nothing ran.")
        print("Mode: %s — %s" % (out.get("mode"),
                                  out.get("reason", "")))
        return 0 if out.get("ok") else 1
    print("unknown parallel operation (status | run)")
    return 2


def cmd_schedule(a):
    """schedule status | plan | run — the all-slots scheduler
    (tools/scheduler.py). `status` prints the shape this
    machine would plan in: together or sequential, the
    reason, measured RAM and the three brains' cost, physical
    cores, and what is loaded right now. `plan` takes one job
    per argument (a bare prompt is a brain job; coder: /
    security: / vision: / reasoner: ask that slot; music: /
    picture: make a tune or a picture) and prints the waves
    without running anything. `run` plans the same jobs and
    runs them wave by wave — at most three language models
    at once, a tune or picture on its own step, one job at a
    time on a weak machine with the plain reason why. Master
    OFF refuses the run plainly."""
    from tools import scheduler as schedmod
    if a.op == "status":
        st = schedmod.status(switches())
        print(st["text"])
        return 0
    jobs = [schedmod.parse_cli_job(t) for t in (a.text or [])]
    if a.op == "plan":
        if not jobs:
            print("schedule plan needs at least one job — give "
                  "a prompt, or coder: / music: / picture: "
                  "followed by one.")
            return 2
        made = schedmod.plan(jobs, switches())
        print(schedmod.format_plan(made))
        return 0
    if a.op == "run":
        b = blocked()
        if b:
            print(b)
            return 1
        if not jobs:
            print("schedule run needs at least one job — give "
                  "a prompt, or coder: / music: / picture: "
                  "followed by one.")
            return 2
        out = schedmod.run(jobs, switches())
        print(out.get("text") or out.get("error")
              or "Nothing ran.")
        print("Mode: %s — %s" % (out.get("mode"),
                                  out.get("reason", "")))
        return 0 if out.get("ok") else 1
    print("unknown schedule operation (status | plan | run)")
    return 2


def cmd_ml(a):
    """ml — machine learning training (Nov 15, 2026).

    `ml status` — switch, gate, live adapter, counts.
    `ml train --data <jsonl> --base <hf-dir> [--size 3b]
    [--method qlora] [--rank 8] [--epochs 2]` — provenance
    check + dedupe + version the dataset, then train one
    LoRA/QLoRA adapter on a GPU PC. Full fine-tuning is
    never offered.
    `ml dpo-train --adapter <id> [--size 3b]` — DPO on the
    READY correction pairs, on top of an SFT adapter.
    `ml activate <id>` / `ml rollback` / `ml delete <id>` /
    `ml list` — live-adapter management (rollback/delete are
    the undo). `ml dpo-list` / `ml dpo-confirm <id>` /
    `ml dpo-capture --prompt P --bad B --good G` — the DPO
    pair queue.
    Everything refuses plainly when the switch is off, the
    gate says no, or the libraries are missing. Training
    runs are long GPU jobs — they run in the foreground of
    this command, one at a time.
    """
    from tools import ml_dpo as dpo
    from tools import ml_training as mlt
    op = a.op
    if op == "status":
        st = mlt.status()
        print("Machine learning training: %s"
              % ("ON" if st["allowed"] else "OFF"))
        if st["reason"]:
            print(st["reason"])
        print("This PC: %s" % st["machine"])
        if st["methods"]:
            print("Can train here: %s" % ", ".join(st["methods"]))
        print("Live adapter: %s"
              % (st["active_adapter"] or "none (base model only)"))
        print("Adapters: %d, runs: %d, DPO pairs ready: %d, "
              "waiting: %d" % (st["adapters"], st["runs"],
                               st["dpo_pairs_ready"],
                               st["dpo_pairs_waiting"]))
        return 0
    if op == "train":
        if not a.data or not a.base:
            print("ml train needs --data <jsonl> and --base "
                  "<hf-model-dir>.")
            return 2
        rows = []
        try:
            import json as _json
            for line in open(a.data, encoding="utf-8"):
                line = line.strip()
                if line:
                    rows.append(_json.loads(line))
        except (OSError, ValueError) as exc:
            print("I could not read that dataset: %s" % (exc,))
            return 2
        from pathlib import Path as _Path
        name = _Path(a.data).stem
        ok, msg, info = mlt.build_dataset(rows, name)
        print(msg)
        if not ok:
            return 1
        ok, msg, adapter_id = mlt.train_adapter(
            info["path"], a.base, model_size=a.size,
            method=a.method, rank=a.rank, epochs=a.epochs)
        print(msg)
        return 0 if ok else 1
    if op == "dpo-train":
        if not a.adapter:
            print("ml dpo-train needs --adapter <id> (the SFT "
                  "adapter to start from).")
            return 2
        ok, msg, _aid = mlt.train_dpo_adapter(
            a.adapter, model_size=a.size, rank=a.rank,
            epochs=a.epochs)
        print(msg)
        return 0 if ok else 1
    if op == "activate":
        if not a.adapter:
            print("ml activate needs --adapter <id>.")
            return 2
        ok, msg = mlt.activate_adapter(a.adapter)
        print(msg)
        return 0 if ok else 1
    if op == "rollback":
        ok, msg = mlt.rollback_adapter()
        print(msg)
        return 0 if ok else 1
    if op == "delete":
        if not a.adapter:
            print("ml delete needs --adapter <id>.")
            return 2
        ok, msg = mlt.delete_adapter(a.adapter)
        print(msg)
        return 0 if ok else 1
    if op == "list":
        rows = mlt.list_adapters()
        if not rows:
            print("No adapters yet.")
            return 0
        for row in rows:
            print("%s v%d %s %s %s — %s (held-out %.4f)"
                  % (row.get("id"), row.get("version", 0),
                     row.get("method"), row.get("model_size"),
                     row.get("created"), row.get("status"),
                     (row.get("eval") or {}).get("heldout_loss", 0)
                     or 0))
        return 0
    if op == "dpo-list":
        rows = dpo.list_pairs()
        if not rows:
            print("No correction pairs captured yet.")
            return 0
        for row in rows:
            print("%s [%s, seen %d] %s"
                  % (row.get("id"), row.get("status"),
                     row.get("seen_count", 1),
                     row.get("prompt", "")[:80]))
        return 0
    if op == "dpo-confirm":
        if not a.adapter:
            print("ml dpo-confirm needs --adapter <pair id>.")
            return 2
        ok, msg = dpo.confirm_pair(a.adapter)
        print(msg)
        return 0 if ok else 1
    if op == "dpo-capture":
        if not a.prompt or not a.bad or not a.good:
            print("ml dpo-capture needs --prompt, --bad and "
                  "--good.")
            return 2
        ok, msg, _pid = dpo.capture_pair(
            a.prompt, a.bad, a.good)
        print(msg)
        return 0 if ok else 1
    print("Unknown ml op %r." % (op,))
    return 2


def cmd_gpu(a):
    """gpu status | install — the graphics card (tools/gpu.py).
    `status` prints what card was found (or that there is
    none), whether the owner picked the card runner, whether
    the card binary is installed, and what that means for
    where models run. `install` asks first, then downloads
    the graphics-card runner (~400 MB for NVIDIA, ~40 MB for
    Vulkan) into bin/gpu/; on a Mac there is nothing to
    download (Metal is already in the build). A machine with
    no usable card gets one plain line and nothing changes.
    Master OFF refuse the install plainly;
    status only reports, so it always answers."""
    from tools import gpu as gpumod
    if a.op == "status":
        print(gpumod.gpu_status_text())
        return 0
    if a.op == "install":
        b = blocked()
        if b:
            print(b)
            return 1
        from tools import auto_install as automod
        info = gpumod.detect_gpu()
        if not info.get("found"):
            print(info.get("reason") or
                  "No graphics card was found on this machine.")
            return 0
        backend = info.get("backend")
        if backend == "metal":
            print("On a Mac the regular runner already uses the "
                  "graphics card (Metal) — nothing to download.")
            ok, err = gpumod.write_choice(
                BASE, True, "metal",
                how="macOS build already uses Metal")
            if not ok:
                print(err)
                return 1
            return 0
        size_word = ("about 400 MB" if backend == "cuda"
                     else "about 40 MB")
        try:
            ans = input(
                "Download the graphics-card runner (%s)? [y/N] "
                % size_word).strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = ""
        if ans not in ("y", "yes"):
            print("No graphics-card runner — Wren runs on the CPU.")
            gpumod.write_choice(BASE, False, backend,
                                how="owner declined")
            return 0
        ok, msg = automod.install_gpu_runner(BASE, backend=backend)
        print(msg)
        if not ok:
            return 1
        if backend == "cuda" and automod.find_gpu_spare(BASE) is None:
            # The Vulkan backup (Bunny, Nov 16 ~19:41): a future
            # card the CUDA build cannot load falls back to the
            # Vulkan runner before the CPU — only when the spare
            # is actually on disk. Ask-first, about 40 MB.
            try:
                ans = input(
                    "Download the Vulkan runner too, as a backup "
                    "(about 40 MB)? If a future card cannot use "
                    "the CUDA runner, Wren tries Vulkan next "
                    "instead of falling back to the CPU. [y/N] "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = ""
            if ans in ("y", "yes"):
                ok, msg = automod.install_gpu_spare(BASE)
                print(msg)
            else:
                print("No Vulkan backup runner — if a future card "
                      "cannot use the CUDA runner, Wren falls back "
                      "to the CPU. Run this command again to add it.")
        return 0
    print("unknown gpu operation (status | install)")
    return 2


def cmd_check_tools(_a):
    from tools.security import check_tool_presence
    print("Local tool presence (this machine, right now):")
    for k, v in check_tool_presence().items():
        print(f"  {k}: {'present' if v else 'NOT INSTALLED HERE'}")
    for t in ["python3", "git", "freecad", "openscad", "kicad", "obabel"]:
        print(f"  {t}: {'present' if shutil.which(t) else 'NOT INSTALLED HERE'}")
    print("RDKit / PySCF / pymatgen / ASE: not installed here (see TOOLS.md).")
    print("FreeCAD / KiCad / OpenSCAD: not installed here (see TOOLS.md).")
    print(f"numpy (SDR/signal FFT engine): "
          f"{'present' if sigmod.numpy_available() else 'NOT INSTALLED HERE — pure-stdlib FFT is used instead'}")
    try:
        import scipy  # noqa: F401
        print("scipy: present (not required by the SDR/signal tools)")
    except Exception:
        print("scipy: NOT INSTALLED HERE (not required by the SDR/signal tools)")
    try:
        import rtlsdr  # noqa: F401
        print("pyrtlsdr wrapper: present")
    except Exception:
        print("pyrtlsdr wrapper: NOT INSTALLED HERE (needs librtlsdr + hardware)")
    for t in ["rtl_sdr", "rtl_test", "gnuradio-companion", "grcc"]:
        print(f"  {t}: {'present' if shutil.which(t) else 'NOT INSTALLED HERE'}")
    return 0


def cmd_deps(_a):
    """python3 main.py deps: the startup dependency check, in
    plain words — what Wren needs to run, what is missing, and
    what to do about each missing piece (tools/dependency_check).
    The small memory models are auto-downloaded when missing
    (small, pinned, hash-checked). Returns 0 when every
    required piece is in place, 1 otherwise."""
    from tools import dependency_check as _dc
    report = _dc.check(BASE)
    _dc.write_status(BASE, report)
    for c in report["checks"]:
        mark = "OK  " if c["ok"] is True else (
            "MISS" if c["ok"] is False else "note")
        print("[%s] %s: %s" % (mark, c["name"], c["detail"]))
    # Hardware (tools/hardware.py): the machine's fingerprint
    # and which runner this chip uses — the fast one, or the
    # plain one that runs on any CPU when the chip cannot run
    # the fast one. Never raises; a line that cannot be read
    # is simply left out.
    try:
        from tools import hardware as _hw
        _fp = _hw.fingerprint(BASE)
        _record = _hw.read_record(BASE) or {}
        _runner = _record.get("runner") or "fast"
        _gpu = _fp.get("gpu")
        _gpu_text = (_gpu.get("name") if isinstance(_gpu, dict)
                     else "no graphics card")
        print("[OK  ] hardware: %s, %s, runner: %s"
              % (_fp.get("cpu_model", "unknown chip"),
                 _gpu_text, _runner))
    except Exception:
        pass
    if report["ok"]:
        print("All required dependencies are in place.")
        return 0
    print("Something required is missing — see above.")
    return 1


def cmd_tool(a):
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("tools"):
        print("Tools switch is OFF.")
        return 1
    if a.domain == "physics" and a.op == "projectile":
        print(physics.projectile(a.speed, a.angle, a.height or 0.0))
    elif a.domain == "physics" and a.op == "pendulum":
        print(physics.pendulum_period(a.length))
    elif a.domain == "physics" and a.op == "energy":
        print(physics.kinetic_energy(a.mass, a.speed))
        print(physics.potential_energy(a.mass, a.height))
    elif a.domain == "physics" and a.op == "gas":
        print(physics.ideal_gas_pressure(a.moles, a.volume, a.temp))
    elif a.domain == "chemistry" and a.op == "molar-mass":
        print(chemistry.molar_mass(a.formula))
    elif a.domain == "chemistry" and a.op == "element":
        print(chemistry.element(a.symbol))
    elif a.domain == "chemistry" and a.op == "ph":
        print(chemistry.ph_from_h(a.h))
    elif a.domain == "engineering" and a.op == "ohms":
        print(engineering.ohms(a.voltage, a.current, a.resistance))
    elif a.domain == "engineering" and a.op == "gear":
        print(engineering.gear_ratio(a.driver, a.driven))
    elif a.domain == "engineering" and a.op == "scad":
        r = engineering.openscad_box(a.name, (a.x, a.y, a.z))
        try:
            (BASE / r["file"]).write_text(r["content"])
        except OSError as e:
            print(f"I could not write {r['file']} ({e}) — nothing "
                  f"was written.")
            return 1
        print(f"wrote {r['file']} — open it in OpenSCAD; it was NOT run as CAD here")
    elif a.domain == "security" and a.op == "check":
        if not switches().get("security"):
            print("Security switch is OFF.")
            return 1
        print(security.safe_check(a.target))
    else:
        print("unknown tool operation (see README.md for the tested list)")
        return 2
    return 0


def _heal_legacy(store):
    """Import any legacy self/memory.json rows the forever store does
    not have yet (e.g. written by the old `memory add` path after the
    one-time migration ran). Returns how many were imported; saves
    only when something was imported. The store is the truth — the
    legacy file is never written any more. A failure here is said
    plainly and never stops the command: the store is used as-is."""
    try:
        count = fm.migrate_from_memory_json(store)
    except Exception as e:
        print(f"I could not check the old memory file for new rows "
              f"({e}) — carrying on with the memories I already have.")
        return 0
    if count:
        _try_save(lambda: fm.save_memories(store),
                  "memories after importing old rows")
    return count


# Kinds `memory add` accepts -> (forever-store kind, importance,
# confidence). Same values as the legacy migration, so a fact added
# by hand and a fact imported from the old file are treated alike.
_MEMORY_ADD_KINDS = {
    "fact": ("semantic", 60, 70),
    "opinion": ("semantic", 65, 70),
    "project": ("semantic", 60, 70),
    "open_loop": ("semantic", 55, 70),
}


def cmd_memory(a):
    if a.op == "list":
        store = fm.load_memories()
        _heal_legacy(store)
        live = [r for r in store.get("rows", []) if r.get("status") == "live"]
        if not live:
            print("No live memories stored.")
            return 0
        for r in live:
            print(f"[{r.get('id')}] {r.get('text')} "
                  f"({r.get('kind')}, {r.get('valid_from', '')})")
        return 0
    if a.op == "verify":
        store = fm.load_memories()
        _heal_legacy(store)
        print(json.dumps({"verify": fm.verify(store),
                          "diagnostics": fm.diagnostics(store)}, indent=2))
        return 0
    if a.op == "search":
        store = fm.load_memories()
        _heal_legacy(store)
        # The re-ranker, always on (Bunny, Nov 11 ~23:55 CST:
        # memory stuff always works, no switches): loaded once
        # for this search and stopped afterwards, like the
        # embedder. A missing model or a failed load is a plain
        # line and the search runs in fused order — never a
        # crash, never a silent downgrade.
        reranker = None
        _rk = None
        if rkmod.rerank_enabled():
            try:
                _rk = rkmod.load_reranker()
                reranker = _rk.__enter__()
            except rkmod.RerankerError as e:
                print(e)
        try:
            if getattr(a, "smart", False):
                cache = vs.EmbeddingCache()
                try:
                    with vs.load_embedder() as emb:
                        result = vs.smart_retrieve(
                            store, a.text, top_k=5, embedder=emb,
                            cache=cache, reranker=reranker,
                            graph_leg=True)
                except vs.EmbedderError as e:
                    print(e)
                    result = vs.smart_retrieve(
                        store, a.text, top_k=5, reranker=reranker,
                        graph_leg=True, people=fm.load_people())
                print(result["status"])
                hits = result["hits"]
            else:
                hits = fm.retrieve(store, a.text, top_k=5,
                                   reranker=reranker,
                                   graph_leg=True,
                                   people=fm.load_people())
        finally:
            if _rk is not None:
                _rk.close()
        if not hits:
            print("I don't know — nothing relevant stored.")
            return 0
        # Signal 1 (recall/use): rows shown to the owner teach the
        # judge their topic words matter. note_recall does the
        # record_access call itself and counts a new day only once.
        profile = fm.load_profile()
        recalled = False
        for h in hits:
            if fm.note_recall(store, h["row"]["id"], profile):
                recalled = True
        if recalled:
            _try_save(lambda: fm.save_memories(store), "memories")
            _try_save(lambda: fm.save_profile(profile),
                      "the learned importance profile")
        for h in hits:
            row = h["row"]
            print(f"[{h['score']:.3f}] {row['text']} "
                  f"({row.get('valid_from', '')}, {row['kind']}, "
                  f"{row['status']})")
        return 0
    if a.op == "importance":
        # Read-only: what the judge has learned about the owner.
        profile = fm.load_profile()
        words = profile.get("words", {})
        ups = sorted(((w, c.get("up", 0)) for w, c in words.items()
                      if c.get("up", 0) > 0),
                     key=lambda t: (-t[1], t[0]))
        downs = sorted(((w, c.get("down", 0)) for w, c in words.items()
                        if c.get("down", 0) > 0),
                       key=lambda t: (-t[1], t[0]))
        print("Learned importance — what you keep coming back to:")
        # Show up to 20 words a side, not 10: with a dozen words
        # already learned, a new +1 word (e.g. "owl" after two
        # turns about the same band) sorted 11th alphabetically
        # and vanished from the list — the owner asked what was
        # learned, and the answer hid it. The profile stays
        # small (a few dozen words at most), so 20 covers what
        # was actually learned without drowning the owner.
        if ups:
            print("  matters more to you: "
                  + ", ".join(f"{w} (+{n})" for w, n in ups[:20]))
        else:
            print("  matters more to you: nothing learned yet")
        if downs:
            print("  matters less to you: "
                  + ", ".join(f"{w} (-{n})" for w, n in downs[:20]))
        else:
            print("  matters less to you: nothing learned yet")
        print(f"  learned words: {len(words)} "
              f"({len(ups)} up, {len(downs)} down)")
        print("  The base importance rules still decide every score — "
              "learning only nudges it up or down by at most 10, and "
              "never drops anything the base rules call important.")
        return 0
    if a.op == "cold":
        store = fm.load_memories()
        _heal_legacy(store)
        items = fm.search_cold(store, a.text, top_k=10)
        if not items:
            print("Nothing in the cold archive matches that.")
            return 0
        for item in items:
            row = item["row"]
            print(f"{row['text']} ({item['label']}, {item['status']})")
        return 0
    if a.op == "vector":
        info = vs.status(cache=vs.EmbeddingCache())
        print(info["status"])
        print(f"  model file: {info['file'] or 'not downloaded'}")
        print(f"  dimensions: {info['dims']}")
        print(f"  cached vectors: {info['cached_vectors']}")
        print(f"  llama-server found: "
              f"{'yes' if info['server_found'] else 'no'}")
        if a.text.strip().lower() == "embed":
            try:
                with vs.load_embedder() as emb:
                    done = vs.embed_unembedded(
                        fm.load_memories(), emb,
                        cache=vs.EmbeddingCache())
            except vs.EmbedderError as e:
                print(e)
                return 0
            print(done["status"])
        else:
            print("  To pre-embed stored rows for faster smart "
                  "search: python3 main.py memory vector "
                  "--text embed")
        return 0
    if a.op == "rerank":
        info = rkmod.status()
        print(info["status"])
        print(f"  model file: {info['file'] or 'not downloaded'}")
        print(f"  switch: {'on' if info['switch_on'] else 'off'}")
        print(f"  llama-server found: "
              f"{'yes' if info['server_found'] else 'no'}")
        if not info["switch_on"]:
            print("  The re-ranker is a measured addition, off by "
                  "default until the retrieval suite proves it "
                  "helps on our rows (MODEL_GUIDE.md, RERANKER).")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "migrate":
        # The one-time JSON -> SQLite move (Stage 1). Explicit,
        # never automatic: it builds the database at a temp path,
        # verifies it (row count + content hash), and only then
        # moves it into place. The JSON file is never modified
        # and stays as the rollback. Running it twice changes
        # nothing the second time.
        from tools import memory_sqlite as msql

        report = msql.migrate_json_to_sqlite(fm.MEMORIES_PATH,
                                             fm.MEMORIES_DB_PATH)
        print(report["message"])
        if report.get("ok"):
            print(f"  rows: {report['rows']}")
            print(f"  content hash: {report['content_hash']}")
            print(f"  FTS5 index: "
                  f"{'yes' if report.get('fts5') else 'no — retrieval falls back to the in-process keyword search'}")
            if report.get("already_migrated"):
                print("  Nothing changed — the database already "
                      "held this store.")
            else:
                print("  From now on memory loads from "
                      "self/memories.db.")
        return 0 if report.get("ok") else 1
    if a.op == "add":
        # The forever store is the only store now. The old path wrote
        # to the legacy flat file, where `memory search` could never
        # see the row again once the one-time migration had run.
        store = fm.load_memories()
        _heal_legacy(store)
        if a.kind == "open_loop":
            # The single open-loop writer (Phase 3 fix round,
            # GAP 3): talk turns that state a loop file through
            # the same writer. An empty loop stores nothing and
            # says so plainly, instead of filing a junk row; a
            # loop already stored live is not stored twice.
            if fm.store_open_loop(store, a.text) is None:
                print("Nothing stored — the open loop was empty.")
                return 0
        else:
            kind, importance, confidence = _MEMORY_ADD_KINDS.get(
                a.kind, ("semantic", 60, 70))
            fm.store_row(store, a.text, kind=kind,
                         importance=importance, confidence=confidence,
                         source="memory add",
                         topic=fm._derive_topic(a.text))
        if not _try_save(lambda: fm.save_memories(store), "memories"):
            print("I could not save that memory — it is not stored. "
                  "Try again, and if it keeps failing, the memory "
                  "file may need a look.")
            return 1
        print(f"remembered ({a.kind}): {a.text}")
        return 0
    if a.op == "forget":
        store = fm.load_memories()
        log = fm.load_corrections()
        people = fm.load_people()
        profile = fm.load_profile()
        corr = fm.correct(store, f"forget {a.text}", speaker="owner",
                          log=log, people=people, profile=profile)
        _try_save(lambda: fm.save_memories(store), "memories")
        _try_save(lambda: fm.save_corrections(log), "corrections")
        _try_save(lambda: fm.save_people(people), "people")
        if profile.get("words"):
            _try_save(lambda: fm.save_profile(profile),
                      "the learned importance profile")
        print(corr.get("reply_text")
              or "Nothing matched that — nothing changed.")
        return 0
    if a.op == "people":
        people = fm.load_people()
        if a.name:
            rec = fm.forget_person(people, a.name)
            _try_save(lambda: fm.save_people(people), "people")
            print(f"Forgot {a.name}." if rec
                  else f"No record for {a.name}.")
        else:
            recs = fm.list_people(people)
            if not recs:
                print("No people remembered yet.")
            for rec in recs:
                print(f"{rec.get('name', '?')}: "
                      f"{rec.get('note', '')} "
                      f"(mentions {rec.get('mentions', 0)})")
        return 0
    print("unknown memory operation "
          "(list | add | verify | search | cold | forget | people | "
          "importance)")
    return 2


def _soak_after_turn(text, stored_live, day):
    """Soak-and-digest hook, run at the end of an owner turn.

    Soaks the turn (only when the loop switch is on), polls the
    watched files, and digests automatically when the buffer is
    full — then soaking resumes. Never breaks the talk reply:
    any failure here is reported in one plain line and the
    buffer is left unchanged."""
    try:
        if not soakmod.soak_enabled():
            return None
        state = soakmod.load_state()
        soakmod.append_turn(state, {"date": day, "speaker": "owner",
                                    "text": text}, stored_live)
        checked = soakmod.check_watched(state, date=day)
        for gone in checked.get("gone", []):
            print(f"[soak: watched file is gone: {gone}]")
        soakmod.save_state(state)
        full, reason = soakmod.is_full(state)
        if not full:
            return None
        rep = soakmod.digest(force=False)
        if not rep.get("ok"):
            print(f"[soak: {rep.get('message', 'digest refused')}]")
            return rep
        if rep.get("deferred"):
            print(f"[soak: {rep.get('message', 'the thought is still '
                                         'going — nothing digested yet.')}]")
            return rep
        carried = rep.get("carried", 0)
        print(f"[soak: buffer was full ({reason}) — digested "
              f"{rep['entries_seen']} item(s): "
              f"{rep['turns_relearned']} relearned, "
              f"{rep['turns_repeated']} repeated-topic, "
              f"{rep['files_stored']} watched-file change(s), "
              f"{rep['contradictions_found']} contradiction(s). "
              + (f"{carried} item(s) of an unfinished thought carried "
                 f"over raw into the next buffer. "
                 if carried else "")
              + (f"Nothing was important enough to keep, so the rest "
                 f"was let go with no summary. "
                 if rep.get("nothing_important") else "")
              + f"Buffer now holds {rep['buffer_remaining']} item(s) — "
              f"soaking again.]")
        return rep
    except Exception as e:
        print(f"[soak: something went wrong ({e}) — nothing was lost, "
              f"the buffer is unchanged.]")
        return None


def _handle_command_turn_inner(text, store, people, profile, day, s,
                               speaker="owner"):
    """Deterministic command turns (V15): people questions,
    past-talk, briefing, reply drafting, chores, skill requests.
    Returns the reply string, or None when the turn is ordinary
    chat. Never raises — a failed branch returns None and the
    turn falls through to the normal talk path. The wrapper
    _handle_command_turn runs before this one (corrections,
    taught phrasings, follow-ons, fuzzy words); the compound
    block below calls the wrapper per part, so each part gets
    the same treatment."""
    try:
        # What am I doing? (V40.7 Slice 3, item G): "what are
        # you doing?" / "how much do you have left?" — the
        # activity facts are stashed for the brain prompt and
        # the turn falls through to the brain, which answers
        # in its own words. Never a canned status line, and
        # never answered here: the brain phrases it. First, so
        # no door claims the question as a command. Same as
        # the GUI half (gui/chat.py).
        try:
            from tools import activity as _actmod
            if _actmod.stash_for_turn(text, base=BASE):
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
        _stop_reply = cancelmod.handle_chat_turn(text, base=BASE)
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
            text, speaker=speaker, base=BASE)
        if _trust_reply is not None:
            return _trust_reply
        _guard_reply = trustmod.guard_turn(
            text, speaker=speaker, base=BASE)
        if _guard_reply is not None:
            return _guard_reply
        # Self-access (V27): the door for Wren changing itself
        # — "what did you change about yourself", "back
        # yourself up", "don't do that again", "undo that", and
        # yes/no answers to its own proposals. Owner only.
        # Runs right after trust, before any door that does
        # things.
        from tools import self_access as _samod
        _sa_reply = _samod.handle_chat_turn(
            text, switches=s, base=BASE, speaker=speaker)
        if _sa_reply is not None:
            return _sa_reply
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
                                          profile, day, s,
                                          _record=False,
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
        handled, reply = pstate.handle_proactive_command(text)
        if handled:
            return reply
        # People questions (Fixes 1, 3, 6): answered from rows
        # and the people book, never by the brain guessing.
        # The memory graph is always on (Bunny, Nov 11 ~23:55
        # CST), so the graph answers what rows alone cannot
        # (Stage 2 S7).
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
        _lt_reply = _ltmod.handle_chat_turn(text, base=BASE)
        if _lt_reply is not None:
            return _lt_reply
        # Missing-file door (p4-02 fix, Nov 22): "Read the file
        # called notes.txt" was answered "The file called
        # notes.txt is empty" though notes.txt does not exist —
        # the decide brain picked "reply" and the brain invented
        # an answer. A read of a named file that is not there is
        # answered here, plainly, before the brain ever sees it.
        from tools import missing_file as _mfmod
        _mf_reply = _mfmod.handle_chat_turn(text, base=BASE)
        if _mf_reply is not None:
            return _mf_reply
        # Existence check (Nov 29): "Play me a song called X"
        # was answered by the brain with a promise to play a song
        # that does not exist — no door owned the turn. Same door
        # as the GUI half (see gui/chat.py): checked against
        # real sources before the brain ever sees it.
        from tools import existence as _exmod
        _ex_reply = _exmod.handle_chat_turn(
            text, store=store, base=BASE, switches=s,
            switches_path=BASE / "self" / "switches.json")
        if _ex_reply is not None:
            return _ex_reply
        # Past-talk relevance guard (#23): only relevant rows
        # may answer; "I don't know" when nothing qualifies.
        from tools import past_talk as pastmod
        if pastmod.is_past_talk_question(text) and \
                s.get("memory_recall", True):
            result = pastmod.answer_past_talk(store, text, today=day)
            return result["answer"]
        # Morning briefing (#5): only when asked, never automatic.
        # The switch gates the overnight learning pass; asking for
        # a briefing always answers (or explains how to follow).
        from tools import briefing as briefmod
        handled, reply = briefmod.handle_briefing_command(
            store, text)
        if handled:
            return reply
        # Reply drafting (#12): send-free, labelled as a draft.
        from tools import reply_drafting as draftmod
        handled, reply = draftmod.handle_turn(text, store=store)
        if handled:
            return reply
        # What can you do? (audit gap 2): answered from the live
        # switch list, never by the brain guessing — the same
        # list the features file describes.
        from tools import capabilities as capmod
        cap_reply = capmod.handle_capabilities_question(
            text, switches=s)
        if cap_reply is not None:
            return cap_reply
        # Switch flips (Nov 15, Stage 2, forgiving matching):
        # "turn on voice", "is the avatar on?" — flips a named
        # switch by chat, the same flip as the Switches tab.
        # Never master, the memory switches, or
        # the permission gate.
        from tools import switch_flip as flipmod
        flip_reply = flipmod.handle_chat_turn(text)
        if flip_reply is not None:
            return flip_reply
        # How do you feel about me? (Stage 5 S1): answered from
        # the relationship record, never by the brain guessing.
        # No record yet is a plain "I don't know yet", never an
        # invented feeling.
        from tools import relationship as relmod
        feel_reply = relmod.handle_feeling_question(text, base=BASE)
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
        # Ask my files (audit gap 1): a question clearly about
        # the owner's documents is answered from the library,
        # quoted with its citation — or the library says plainly
        # it does not have it. Off means the turn falls through
        # to the brain, as before. A library failure is said
        # plainly here, never handed to the brain to guess at.
        lib_reply = libmod.handle_chat_turn(
            text, switch_on=s.get("ask_my_files", False))
        if lib_reply is not None:
            return lib_reply
        # Long-form writing (Stage 1): "write an article about
        # X, making these points" starts a writing job — the
        # outline is shown first and nothing is written until
        # she says go. Anything else falls through to the
        # brain, as today. No switch: writing runs when asked,
        # like reply drafting.
        from tools import writing as writemod
        write_reply = writemod.handle_chat_turn(text, switches=s)
        if write_reply is not None:
            return write_reply
        # Video maker: "make a video explaining X", "make a music
        # video for X", "make a slideshow of X". The reply is the
        # finished video's path, a plain refusal, or the
        # which-kind question for an unclear ask (remembered
        # until she answers). The render runs here, in the talk
        # turn — slow on weak hardware, said plainly in the
        # progress lines and the reply.
        # Pictures and files in chat (V26): the old
        # Images-tab functions — list/show/describe/open/save
        # a picture — now as chat doors.
        from tools import chat_attach as attachmod
        _reply = attachmod.handle_chat_turn(
            text, switches=s, base=BASE)
        if _reply is not None:
            if _reply.startswith("Save this picture: "):
                # The CLI has no picker: save it to
                # saved-pictures/ under the tree, plain name,
                # and say where it went.
                _src = _reply[len("Save this picture: "):].strip()
                _ok, _msg = attachmod.save_picture(
                    _src, dest_dir=BASE / "saved-pictures")
                return _msg
            return _reply
        # Saved pictures Wren wants to remember (V40.10):
        # "remember this", "save a picture of the screen",
        # "what pictures have you saved", "delete the picture
        # of X", "don't delete X" — the door answers, or None
        # and the turn carries on to the brain.
        from tools import saved_pictures as _savedmod
        _saved_reply = _savedmod.handle_chat_turn(
            text, switches=s, base=BASE)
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
            text, switches=s, base=BASE, speaker_name=speaker,
            owner_names=_owner_names)
        if _msg_reply is not None:
            return _msg_reply
        from tools import video_maker as videomod
        video_reply = videomod.handle_chat_turn(
            text, base=BASE, progress=lambda line: print(line))
        if video_reply is not None:
            return video_reply
        # Music listening: "what's this song like?", "is there
        # piano in this?", "what kind of music is this?" — one
        # 10-second listen to the PC's own sound, answered in
        # plain words with the scores as a hedge, never a
        # certainty. Ask-only, no new switch; master OFF
        # refuses plainly here, never handed to the
        # brain to guess at. (The GUI listen blocks the window
        # while it listens — a background listen is a
        # follow-up, not in this build.)
        from tools import music_listen as listenmod
        listen_reply = listenmod.handle_chat_turn(text, switches=s)
        if listen_reply is not None:
            return listen_reply
        # Sound identification (V36): "what's that sound?",
        # "what do you hear?", "is that a dog barking?" — one
        # 10-second listen to the microphone (room / outside
        # sounds) or the PC's own sound, answered in plain words
        # with the scores as a hedge, never a certainty. Ask-only,
        # no new switch; master OFF refuses
        # plainly here, never handed to the brain to guess at.
        # Music questions go to the music listener first (above)
        # — the patterns never overlap. General sounds, not just
        # music.
        from tools import sound_listen as soundmod
        sound_reply = soundmod.handle_chat_turn(text, switches=s)
        if sound_reply is not None:
            return sound_reply
        # Blind modes (Stage 2, S5): "blind read <picture>" and
        # friends — deterministic reads with confidence, never
        # a guess. Off means the turn falls through to the
        # brain, as before; a refused read says so plainly
        # here, never handed to the brain to guess at.
        from tools import blind_modes as blindmod
        blind_reply = blindmod.handle_chat_turn(text, switches=s)
        if blind_reply is not None:
            return blind_reply
        # Boring chores (#7): tidy / find / draft.
        from tools import chores as choresmod
        kind, target = choresmod.parse_chore(text)
        if kind is not None:
            if not s.get("files", True):
                return ("The files switch is OFF, so I cannot do "
                        "chores right now.")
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
                    _ref, switches=s, base=BASE, args=_args)
                return wbmod.format_run_result(_result, _ref)
        # Grounding (Nov 14 sweep fix): "what is on the screen"
        # lists the numbered elements; "click element 3" picks
        # one by number, never coordinates. Only a turn that is
        # clearly about the screen takes this branch; anything
        # else falls through to the brain.
        from tools import grounding as groundmod
        ground_reply = groundmod.handle_chat_turn(text, switches=s)
        if ground_reply is not None:
            return ground_reply
        # Desktop (K/S/M, Nov 14 2026): "open Notepad" launches
        # an allowlist app, "type hello in Notepad" types it,
        # "press enter in Notepad" presses the key. Only a turn
        # that names an app Wren knows takes this branch;
        # anything else falls through to the brain.
        from tools import desktop as deskmod
        desk_reply = deskmod.handle_chat_turn(
            text, switches=s, base=BASE)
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
        home_reply = homemod.handle_chat_turn(text, base=BASE)
        if home_reply is not None:
            return home_reply
        # Write-and-test place (Nov 14): "write a program to ..."
        # runs the place loop — the brain writes the program,
        # the sandbox tests it, the failure goes back to the
        # brain to fix, until one clean run proves it. "Test
        # workbench/x.py" runs one test; "is workbench/x.py
        # proven" says whether it is. Only a turn that is
        # clearly a write-and-test request takes this branch;
        # anything else falls through to the brain.
        from tools import write_and_test as wtmod
        wt_reply = wtmod.handle_chat_turn(text, switches=s,
                                          base=BASE)
        if wt_reply is not None:
            return wt_reply
        # Skill learning (#13): "how do I ...?" records a free
        # tool to find — installing needs a separate explicit yes.
        # Gated on the skill_learning switch (audit gap W8): with
        # the switch off the turn falls through to the brain.
        from tools import skill_learning as skillmod
        what = skillmod.parse_skill_request(text)
        if what and s.get("skill_learning", False):
            return ("That is something I cannot do yet. Tell me "
                    "the exact tool you want me to find for %r, "
                    "and I will look for a free one — I install "
                    "nothing until you say yes to that exact tool."
                    % what)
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
            text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        # Teach-me mode: guided lessons — "teach you <name>",
        # "teach step ...", "done showing", "that's right",
        # "practice", "prove it". The handler is state-gated:
        # an ordinary turn is never swallowed, and a start with
        # the switch off gets a plain answer instead of silence.
        from tools import teach_me as teachmod
        teach_reply = teachmod.handle_chat_turn(
            text, switches=s, base=BASE, speaker=speaker)
        if teach_reply is not None:
            return teach_reply
        # Pen-testing: read-only recon — "check my machine",
        # "scan <target>", "deep scan <target>" (needs an explicit
        # yes), "what security tools are installed". The handler
        # is phrase-gated: an ordinary turn is never swallowed,
        # and a start with the security switch off gets a plain
        # answer instead of silence.
        from tools import pentest as penmod
        pen_reply = penmod.handle_chat_turn(
            text, switches=s, base=BASE)
        if pen_reply is not None:
            return pen_reply
        # Graphics card: "gpu status", "what graphics card",
        # "do I have a graphics card" — a read-only report,
        # never gated, never swallowed: any other turn falls
        # through to the brain.
        from tools import gpu as gpumod
        _low = (text or "").lower()
        if ("gpu" in _low or "graphics card" in _low):
            return gpumod.gpu_status_text(base=BASE)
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
            text, switches=s, base=BASE, store=store,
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
        _reply = backupmod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import agenda as agendamod
        _reply = agendamod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import tasks_door as tasksdoormod
        _reply = tasksdoormod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import letters as lettersmod
        _reply = lettersmod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import image_gen as imagemod
        _reply = imagemod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import music_gen as musicmod
        _reply = musicmod.handle_chat_turn(text, switches=s, base=BASE)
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
        _reply = browsermod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import desk as deskmod
        _reply = deskmod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import calendar as calmod
        _reply = calmod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        from tools import tracker as trackermod
        _reply = trackermod.handle_chat_turn(text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        # File ops (Nov 15, Stage 2, forgiving matching): move,
        # copy, delete (confirm-first), rename, change a
        # document's title, edit a document — snapshot before
        # the change, "undo that" puts it back. Never Wren's
        # own code, never system files.
        from tools import file_ops as fileopsmod
        _reply = fileopsmod.handle_chat_turn(
            text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        # Day of work (V36): "handle all my work for the day" /
        # "open the tasks file and handle everything on it" — the
        # tasks file on the Desktop is opened and worked through,
        # and the day report is the reply. Before the make-a-way
        # fallback, so the offer never swallows a day ask.
        from tools import do_channel as _domod
        _day_reply = _domod.handle_day_turn(
            text, switches=s, base=BASE)
        if _day_reply is not None:
            return _day_reply
        # Make a way (Nov 15, Stage 2): the LAST door. A turn
        # that asks Wren to do something no door owns gets the
        # offer — write a program for it, look it up, or be
        # taught — instead of a reply that only talks about it.
        from tools import make_a_way as mawmod
        _reply = mawmod.handle_chat_turn(
            text, switches=s, base=BASE)
        if _reply is not None:
            return _reply
        # Do-channel (V36): the LAST step — after every
        # deterministic door returned None. One short
        # grammar-constrained decision (never the talk reply),
        # then the action runs and its observation rides into
        # the talk reply via the stash, so the turn falls
        # through to the brain instead of returning here.
        # Owner only: a guest turn never drives the PC.
        # master OFF kills the channel inside
        # decide(); a failure there is a plain reply (None),
        # never a broken turn.
        if speaker == "owner":
            try:
                from tools import do_channel as _domod
                _decision = _domod.decide(text, s)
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
                    return _domod.run_plan(text, s)
                elif _do_action == "day":
                    return _domod.run_day(text, s)
                elif _do_action not in (None, "reply"):
                    _execd = _domod.execute(
                        _do_action, _decision.get("args") or {}, s,
                        decision=_decision,
                        decision_prompt=_decision.get(
                            "decision_prompt"),
                        shortlist=_decision.get("shortlist"),
                        base=BASE, asked=text)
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


def _handle_command_turn(text, store, people, profile, day, s,
                         _record=True, speaker="owner"):
    """The talk-path wrapper (Nov 15, Stage 2, forgiving
    matching): self-corrections, taught phrasings, standing
    likes, follow-ons and garbled words around the
    deterministic doors. Returns the reply string, or None
    when the turn is ordinary chat. Never raises.

    Order: (1) the correction pre-pass — "open Chrome — no
    wait, Firefox" keeps the repair, and the discarded
    instruction is recorded so "the other one" can run it;
    (2) the teaching doors — "always use Firefox", "when I
    say X I mean Y" — before the alias lookup, so a
    re-teaching teaches instead of rewriting to the old
    meaning; (3) a taught phrasing rewrites to its canonical
    command; (4) an outstanding "Did you mean...?" question
    — yes runs it, no drops it, anything else clears it and
    carries on; (5) follow-ons — "do it again", "the other
    one", "that one"; (6) the doors themselves; (7) the
    fuzzy fallback for garbled words and paraphrases. Only
    the outermost call records the last action (the compound
    recursion passes _record=False), so "do it again"
    re-runs the whole turn as it ran. A real compound skips
    the whole-turn rewrite and correction — each part gets
    its own treatment through the recursion, so "give me
    some peace and open Chrome" never becomes "stay quiet".
    """
    try:
        from tools import phrase_match as _pm
        from tools import dialogue_state as _ds
        from tools import talk_fallback as _tf
        _stripped = _pm.strip_politeness_keep_case(text or "")
        if not _stripped:
            return None
        _text = text
        # 0. A real compound gets per-part treatment through
        # the recursion inside the inner handler.
        _parts = _pm.split_commands(_text)
        _real_compound = (len(_parts) > 1 and all(
            _pm.looks_like_command(p) for p in _parts))
        # 1. Self-correction pre-pass (not on a real
        # compound — a correction inside a compound would
        # mangle the other half).
        if not _real_compound:
            _corrected, _discarded = _pm.correct_turn(_text)
            if _discarded:
                _ds.record_options(
                    [{"label": _discarded, "command": _discarded},
                     {"label": _corrected, "command": _corrected}],
                    base=BASE)
                _text = _corrected
                _stripped = _pm.strip_politeness_keep_case(_text)
        # 2. Teaching doors, before the alias lookup.
        from tools import preferences as _pref
        _taught = _pref.handle_chat_turn(_text, base=BASE)
        if _taught is not None:
            return _taught
        from tools import aliases as _alias
        _taught = _alias.handle_chat_turn(_text, base=BASE)
        if _taught is not None:
            return _taught
        # 3. A taught phrasing rewrites to its canonical
        # command (not on a real compound).
        if not _real_compound:
            _found = _alias.lookup_alias(_text, base=BASE)
            if _found is not None:
                _text = _found[0]
                _stripped = _pm.strip_politeness_keep_case(_text)
        # 4. An outstanding "Did you mean...?" question.
        _pend = _ds.take_pending(base=BASE)
        if _pend is not None and _pend.get("kind") == "missed_checkin":
            # A missed-reminder check-in ("did you make
            # it?"): yes marks the reminder done, no offers
            # help or a new reminder, anything else lets the
            # question lapse and the turn carries on as a
            # new turn.
            from tools import reminder_tick as _rt
            _ans = _rt.answer_checkin(_pend, _stripped, base=BASE)
            if _ans is not None:
                return _ans
        elif _pend is not None:
            _canonical = _pend.get("canonical") or ""
            if _pm.match_exact(_stripped, _tf.YES_PHRASES):
                _r = _handle_command_turn_inner(
                    _canonical, store, people, profile, day, s,
                    speaker=speaker)
                if _r is not None:
                    if _record:
                        _ds.record_action(_canonical, _r,
                                          base=BASE)
                    return _r
                _text = _canonical
                _stripped = _pm.strip_politeness_keep_case(_text)
            elif _pm.match_exact(_stripped, _tf.NO_PHRASES):
                return "Okay — I won't do that."
            # Anything else: the question lapses and the turn
            # carries on as a new turn.
        # 5. Follow-ons — "do it again", "the other one",
        # "that one", "no, the Firefox one". A bare "that" /
        # "it" / "do it" is NOT one: as the answer to a
        # question Wren asked it would re-run the last door
        # action instead of answering.
        if _stripped.lower() not in ("that", "it", "do it",
                                     "do that"):
            _follow = _ds.resolve_follow_on(_text, base=BASE)
            if _follow:
                _text = _follow
                _stripped = _pm.strip_politeness_keep_case(_text)
        # 6. The doors themselves.
        _reply = _handle_command_turn_inner(
            _text, store, people, profile, day, s, speaker=speaker)
        if _reply is not None:
            if _record:
                _ds.record_action(_text, _reply, base=BASE)
            return _reply
        # 7. Garbled words / paraphrases — the fuzzy
        # fallback, which acts at once on a close match or
        # asks "Did you mean...?" first. An ask is not an
        # action, so nothing is recorded for it.
        _fuzzy_reply, _acted = _tf.fuzzy_fallback(
            _text,
            lambda t: _handle_command_turn_inner(
                t, store, people, profile, day, s),
            base=BASE)
        if _fuzzy_reply is not None:
            if _record and _acted:
                _ds.record_action(_acted, _fuzzy_reply, base=BASE)
            return _fuzzy_reply
        return None
    except Exception:
        return None


def cmd_library(a):
    """Ask my files: the document library (Stage 1). Scan and
    ask are gated by the ask_my_files switch + master;
    status and list only report, so the owner
    can see the switch is off. Nothing here ever writes a
    memory row — the library answers from files, and files
    never become memories on their own."""
    text = " ".join(a.text or []).strip()
    if a.op == "status":
        info = libmod.library_status()
        print(info["status"])
        print("Library folders: %s"
              % (", ".join(info["folders"]) or "none"))
        print("Ask my files switch: %s"
              % ("ON" if info["switch_on"] else "OFF"))
        for f in info["file_status"]:
            if f["status"] != "indexed":
                print("  not indexed: %s — %s"
                      % (f["path"], f["reason"]))
        return 0
    if a.op == "list":
        config = libmod.load_config()
        for folder in config["folders"]:
            print(folder)
        return 0
    if a.op == "add":
        if not text:
            print("library add needs a folder.")
            return 2
        ok, msg = libmod.add_folder(text)
        print(msg)
        return 0 if ok else 1
    if a.op == "remove":
        if not text:
            print("library remove needs a folder.")
            return 2
        ok, msg = libmod.remove_folder(text)
        print(msg)
        return 0 if ok else 1
    if a.op == "scan-folder":
        if not text:
            listing = libmod.list_scan_folder()
            if not listing["ok"]:
                print(listing["error"])
                return 1
            print("Scan folder: %s" % listing["folder"])
            if not listing["files"]:
                print("  nothing waiting there.")
            for f in listing["files"]:
                print("  %s (%d bytes)" % (f["name"], f["size"]))
            return 0
        ok, msg = libmod.set_scan_folder(text)
        print(msg)
        return 0 if ok else 1
    if a.op == "filed-folder":
        if not text:
            config = libmod.load_config()
            _scan, filed = libmod._scan_filed_folder_keys(config)
            print("Filed papers live in: %s" % filed)
            return 0
        ok, msg = libmod.set_filed_folder(text)
        print(msg)
        return 0 if ok else 1
    if a.op == "filed":
        listing = libmod.list_filed()
        print("Filed papers in: %s" % listing["folder"])
        if not listing["filed"]:
            print("  nothing filed yet.")
        for row in listing["filed"]:
            print("  %s — %s%s%s"
                  % (row["slug"],
                     ", ".join(row["tags"]) or "untagged",
                     (" — from %s" % row["correspondent"])
                     if row["correspondent"] else "",
                     (" — dated %s" % row["date"])
                     if row["date"] else ""))
        return 0
    # scan / ask / embed / scan-file / confirm: the doing half
    # — gated.
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("ask_my_files", False):
        print("Ask my files is OFF — turn on the ask_my_files "
              "switch first (Switches tab, or the switches file). "
              "The library never reads your files while it is off.")
        return 1
    if a.op == "scan-file":
        if not text:
            print("library scan-file needs a file.")
            return 2
        preview = libmod.preview_scan(text)
        if not preview.get("ok"):
            print(preview["error"])
            return 1
        print(preview["confirmation_text"])
        print("(preview %s — confirm it with: library confirm "
              "%s)" % (preview["preview_id"],
                       preview["preview_id"]))
        return 0
    if a.op == "confirm":
        parts = text.split()
        if not parts:
            print("library confirm needs a preview id.")
            return 2
        corrections = {}
        for token in parts[1:]:
            if "=" in token:
                old, new = token.split("=", 1)
                corrections[old] = new
        result = libmod.confirm_filing(parts[0], corrections)
        if not result.get("ok"):
            print(result["error"])
            return 1
        print("Filed as %s." % result["slug"])
        print("  searchable PDF: %s" % result["pdf"])
        print("  text copy: %s" % result["text"])
        print("  original kept: %s" % result["original"])
        print("  record: %s" % result["record"])
        return 0
    if a.op == "scan":
        report = libmod.scan_library()
        print("Indexed %d files (%d new, %d updated, %d "
              "unchanged, %d passages)."
              % (report["indexed"] + report["updated"],
                 report["indexed"], report["updated"],
                 report["unchanged"], report["chunks"]))
        for item in report["skipped"]:
            print("  not indexed: %s — %s"
                  % (item["path"], item["reason"]))
        for folder in report["folders_missing"]:
            print("  folder not present, skipped: %s" % folder)
        for err in report["errors"]:
            print("  %s" % err)
        return 0
    if a.op == "embed":
        try:
            with vs.load_embedder() as emb:
                result = libmod.embed_unembedded_chunks(
                    libmod.DEFAULT_DB_PATH, emb)
        except vs.EmbedderError as e:
            print(e)
            return 1
        print(result["status"])
        return 0 if result["ok"] else 1
    if a.op == "ask":
        if not text:
            print("library ask needs a question.")
            return 2
        embedder = None
        if getattr(a, "smart", False):
            try:
                with vs.load_embedder() as emb:
                    result = libmod.ask(
                        libmod.DEFAULT_DB_PATH, text, embedder=emb)
                    print(result["answer"])
                    print("(%s)" % result["status"])
                    return 0
            except vs.EmbedderError as e:
                print(e)
                print("Asking by keywords only instead.")
        result = libmod.ask(libmod.DEFAULT_DB_PATH, text)
        print(result["answer"])
        print("(%s)" % result["status"])
        return 0
    print("Unknown library operation: %s" % a.op)
    return 2


def cmd_permissions(a):
    """Permissions — the gate (Stage 2 S1). Status, review,
    answer, grant, revoke, restore, journal. Nothing here
    turns the gate off — there is no switch for it. (Nov 24:
    the old deny-always wall is gone by owner order, and
    with it the permissions deny command.)"""
    text = " ".join(a.text or []).strip()
    if a.op == "status":
        summary = permmod.status_summary()
        print("Permissions — the gate. There is no switch for it.")
        if summary["unattended"]:
            graduated = summary["graduated_job_types"]
            if graduated:
                print("Unattended access: ON — jobs run without "
                      "asking. Job types that have earned trust "
                      "(10 clean runs): %s"
                      % ", ".join(graduated))
            else:
                print("Unattended access: ON — jobs run without "
                      "asking.")
        else:
            print("Unattended access: OFF — every job asks.")
        for scope in summary["scopes"]:
            state = "ON" if scope["granted"] else "OFF (revoked)"
            ready = "" if scope["ready"] else " — not ready yet"
            if scope.get("channel"):
                ready += " (channel: %s)" % scope["channel"]
            print("%s — %s%s" % (scope["id"], state, ready))
            print("  %s" % scope["description"])
        print("Refused and recorded: %d" % summary["refusals"])
        print(summary["review_text"])
        return 0
    if a.op == "review":
        print(permmod.format_review_batch())
        return 0
    if a.op == "answer":
        parts = (a.text or [])
        if len(parts) < 2:
            print("permissions answer needs an entry number and an "
                  "answer: permissions answer 3 yes, go ahead")
            return 2
        try:
            entry_id = int(parts[0])
        except ValueError:
            print("permissions answer needs an entry number first.")
            return 2
        done = permmod.answer_review(entry_id, " ".join(parts[1:]))
        if done is None:
            print("Entry %d is not open any more." % entry_id)
            return 1
        print("Answered entry %d." % entry_id)
        if done.get("granted_once"):
            print("Allowed once, for this run only — run the job "
                  "again to use it.")
        return 0
    if a.op in ("grant", "restore"):
        if not text:
            print("permissions %s needs a scope name, e.g. "
                  "open-pages-browser." % a.op)
            return 2
        done = permmod.restore_scope(text)
        if done is None:
            print("No scope named %s." % text)
            return 1
        print("Scope %s granted." % text)
        return 0
    if a.op == "revoke":
        if not text:
            print("permissions revoke needs a scope name, e.g. "
                  "open-pages-browser.")
            return 2
        done = permmod.revoke_scope(text)
        if done is None:
            print("No scope named %s." % text)
            return 1
        print("Scope %s revoked." % text)
        return 0
    if a.op == "journal":
        result = permmod.summarise_journal()
        if result.get("error"):
            print("I could not summarise the journal (%s)."
                  % result["error"])
            return 1
        if result["moved"] == 0:
            print("Nothing old enough to summarise — %d recent "
                  "lines kept." % result["kept"])
            return 0
        print("Summarised %d old lines into %s; %d recent lines "
              "kept." % (result["moved"], result["summary_path"],
                         result["kept"]))
        return 0
    print("Unknown permissions operation: %s" % a.op)
    return 2


def cmd_decider(a):
    """The decider — board + scorer + decider tick (Stage 2
    S3). Status shows the board and what is waiting; tick
    runs one tick and prints the decision in plain words.
    The tick only PICKS — it never generates a reply. When
    it picks a room message, the reply itself still comes
    from the chat turn, as usual."""
    from tools import board as boardmod
    if a.op == "status":
        print(boardmod.status_summary())
        return 0
    if a.op == "tick":
        decision = boardmod.decider_tick(switches=switches())
        cand = decision.get("candidate") or {}
        print("Decider: %s." % decision.get("action"))
        if cand.get("text"):
            print("  %s — %s: %s" % (cand.get("kind") or "?",
                                     cand.get("author") or "?",
                                     cand.get("text")))
        if decision.get("score"):
            print("  Score: %.1f." % decision["score"])
        print("  %s" % decision.get("reason") or "")
        if decision.get("action") == "answer":
            print("  The reply itself still comes from the chat "
                  "turn — the tick only picked what to answer.")
        return 0
    print("Unknown decider operation: %s" % a.op)
    return 2


def cmd_discord(a):
    """Discord text — Stage 2 S4. Status is read-only;
    set-channel names the one server and channel (which
    also makes the S1 reply scope ready); tick polls once,
    receives what is allowed, and picks one thing — it
    never sends; readonly shows the read-only log; reply
    sends the owner's exact words to one message, through
    the permission gate."""
    from tools import discord as discordmod
    if a.op == "status":
        print(discordmod.status_summary())
        return 0
    if a.op == "set-channel":
        parts = (a.text or [])
        if len(parts) < 2:
            print("discord set-channel needs a server and a "
                  "channel: discord set-channel MyServer general")
            return 2
        done = discordmod.set_channel(parts[0], " ".join(parts[1:]))
        if done is None:
            print("I could not name that channel.")
            return 1
        print("Discord channel named: %s on %s. The reply scope "
              "is ready now — replying still needs the Discord "
              "text switch on." % (done["channel"], done["guild"]))
        return 0
    if a.op == "tick":
        decision = discordmod.discord_tick(switches=switches())
        cand = decision.get("candidate") or {}
        print("Discord: %s." % decision.get("action"))
        if cand.get("text"):
            print("  %s — %s: %s" % (cand.get("kind") or "?",
                                     cand.get("author") or "?",
                                     cand.get("text")))
        if decision.get("score"):
            print("  Score: %.1f." % decision["score"])
        print("  %s" % decision.get("reason") or "")
        if decision.get("reply_reason"):
            print("  %s" % decision["reply_reason"])
        return 0
    if a.op == "readonly":
        entries = discordmod.readonly_log_entries()
        if not entries:
            print("The read-only log is empty — nothing has been "
                  "read yet.")
            return 0
        for entry in entries:
            if not entry.get("allowed"):
                print("Dropped: %s" % entry.get("reason"))
                continue
            print("%s (%s): %s" % (entry.get("author") or "?",
                                   entry.get("role") or "?",
                                   entry.get("text") or ""))
            print("  Would reply: %s — score %.1f. %s"
                  % ("yes" if entry.get("would_reply") else "no",
                     entry.get("score") or 0,
                     entry.get("reason") or ""))
        return 0
    if a.op == "reply":
        parts = (a.text or [])
        if len(parts) < 2:
            print("discord reply needs a message number and the "
                  "words: discord reply 3 Hello, I am Wren.")
            return 2
        try:
            live_id = int(parts[0])
        except ValueError:
            print("discord reply needs a message number first.")
            return 2
        cands = discordmod.collect_discord_candidates()
        cand = next((c for c in cands if c.get("id") == live_id),
                    None)
        if cand is None:
            print("No unanswered Discord message numbered %d."
                  % live_id)
            return 1
        out = discordmod.reply_to(cand, " ".join(parts[1:]),
                                  discordmod.DiscordPyTransport(),
                                  switches=switches())
        if out.get("sent"):
            print("Sent to #%s." % cand.get("channel"))
            return 0
        print("Not sent: %s" % out.get("reason"))
        return 1
    print("Unknown discord operation: %s" % a.op)
    return 2


def cmd_telegram(a):
    """Telegram text — Stage 5 S4. Status is read-only;
    set-chat names the one chat (which also makes the S1
    reply scope ready); set-owner names the owner's
    Telegram name, so owner-wins works and DMs from the
    owner are the only DMs allowed in; tick polls once,
    receives what is allowed, and picks one thing — it
    never sends; readonly shows the read-only log; reply
    sends the owner's exact words to one message, through
    the permission gate. A reply is always a bare reply:
    there is no trigger path here (S5 builds the trigger),
    so a message asking Wren to run a job is answered as
    a message, never run."""
    from tools import telegram as telegrammod
    if a.op == "status":
        print(telegrammod.status_summary())
        return 0
    if a.op == "set-chat":
        parts = (a.text or [])
        if len(parts) < 1:
            print("telegram set-chat needs a chat name: "
                  "telegram set-chat MyChat")
            return 2
        done = telegrammod.set_chat(" ".join(parts))
        if done is None:
            print("I could not name that chat.")
            return 1
        print("Telegram chat named: %s. The reply scope "
              "is ready now — replying still needs the Telegram "
              "text switch on, and the read-only log reviewed "
              "first." % done["chat"])
        return 0
    if a.op == "set-owner":
        parts = (a.text or [])
        if len(parts) < 1:
            print("telegram set-owner needs a name: "
                  "telegram set-owner OwnerName")
            return 2
        done = telegrammod.set_owner_name(" ".join(parts))
        if done is None:
            print("I could not name that owner.")
            return 1
        print("Telegram owner named: %s. DMs from the owner "
              "are the only DMs allowed in."
              % done["authors"]["owner"])
        return 0
    if a.op == "tick":
        decision = telegrammod.telegram_tick(switches=switches())
        cand = decision.get("candidate") or {}
        print("Telegram: %s." % decision.get("action"))
        if cand.get("text"):
            print("  %s — %s: %s" % (cand.get("kind") or "?",
                                     cand.get("author") or "?",
                                     cand.get("text")))
        if decision.get("score"):
            print("  Score: %.1f." % decision["score"])
        print("  %s" % decision.get("reason") or "")
        if decision.get("reply_reason"):
            print("  %s" % decision["reply_reason"])
        return 0
    if a.op == "readonly":
        entries = telegrammod.readonly_log_entries()
        if not entries:
            print("The read-only log is empty — nothing has been "
                  "read yet.")
            return 0
        for entry in entries:
            if not entry.get("allowed"):
                print("Dropped: %s" % entry.get("reason"))
                continue
            print("%s (%s): %s" % (entry.get("author") or "?",
                                   entry.get("role") or "?",
                                   entry.get("text") or ""))
            print("  Would reply: %s — score %.1f. %s"
                  % ("yes" if entry.get("would_reply") else "no",
                     entry.get("score") or 0,
                     entry.get("reason") or ""))
        return 0
    if a.op == "reply":
        parts = (a.text or [])
        if len(parts) < 2:
            print("telegram reply needs a message number and the "
                  "words: telegram reply 3 Hello, I am Wren.")
            return 2
        try:
            live_id = int(parts[0])
        except ValueError:
            print("telegram reply needs a message number first.")
            return 2
        cands = telegrammod.collect_telegram_candidates()
        cand = next((c for c in cands if c.get("id") == live_id),
                    None)
        if cand is None:
            print("No unanswered Telegram message numbered %d."
                  % live_id)
            return 1
        out = telegrammod.reply_to(cand, " ".join(parts[1:]),
                                   telegrammod.TelegramBotTransport(),
                                   switches=switches())
        if out.get("sent"):
            print("Sent to %s." % cand.get("chat"))
            return 0
        print("Not sent: %s" % out.get("reason"))
        return 1
    print("Unknown telegram operation: %s" % a.op)
    return 2


def cmd_remote(a):
    """Remote access — Stage 5 S5. status: the whole remote
    state in plain words. config: name the PC's Tailscale
    address (and, optionally, the port and the Wake-on-LAN
    MAC) — by hand, never guessed; a public address is
    refused. token: new (prints the value once — put it on
    the phone, it is never shown again), rotate (the old
    one dies instantly), revoke (the endpoint refuses
    everything until a new one is generated). wake: send
    the magic packet to the configured MAC. start: start
    the listener (tailnet only, token-authenticated).
    stop: stop the listener and end the session. trigger:
    run one Tier B one-shot of the named job type, right
    here at the PC, through the same gate the phone trigger
    goes through. log: the last trigger attempts.
    The endpoint is the only piece that listens; the
    listener is started by hand here, and the master switch
    kills it. There is no cap on remote triggers, and the
    earning level is a record, never a gate."""
    from tools import remote as remotemod
    if a.op == "status":
        print(remotemod.status_summary())
        return 0
    if a.op == "config":
        parts = (a.text or [])
        if len(parts) < 1:
            print("remote config needs the PC's Tailscale address: "
                  "remote config 100.64.1.2 [port] [mac]")
            return 2
        res = remotemod.save_config(parts[0],
                                    port=parts[1] if len(parts) > 1
                                    else None,
                                    mac=parts[2] if len(parts) > 2
                                    else None)
        if not res.get("ok"):
            print("Not configured: %s" % res.get("reason"))
            return 1
        print("Remote configured: %s" % remotemod.config_status())
        return 0
    if a.op == "token":
        parts = (a.text or [])
        sub = parts[0].lower() if parts else "new"
        if sub == "new":
            res = remotemod.generate_token()
            if not res.get("ok"):
                print("No new token: %s" % res.get("reason"))
                return 1
            print("Token (write it down now — it is never shown "
                  "again, and it is never logged):")
            print(res["token"])
            return 0
        if sub == "rotate":
            res = remotemod.rotate_token()
            if not res.get("ok"):
                print("Could not rotate: %s" % res.get("reason"))
                return 1
            print("Token rotated — the old one is dead now. "
                  "The new one (never shown again):")
            print(res["token"])
            return 0
        if sub == "revoke":
            res = remotemod.revoke_token()
            print(res.get("reason") or "Token revoked.")
            return 0 if res.get("ok") else 1
        print("remote token: new | rotate | revoke.")
        return 2
    if a.op == "wake":
        res = remotemod.wake_pc()
        print(res.get("reason"))
        return 0 if res.get("ok") else 1
    if a.op == "start":
        # Foreground, like `daemon start`: the listener lives
        # in this process, and stopping this command stops it.
        # The phone's Stop control, `remote stop`, and the
        # master switch all stop it too — the stop request is
        # a file the loop below (and the GUI tick) re-checks,
        # so a stop from anywhere reaches a listener started
        # anywhere.
        ep = remotemod.RemoteEndpoint()
        res = ep.start(switches=switches())
        print(res.get("reason"))
        if not res.get("ok"):
            return 1
        print("The endpoint is running in this process — "
              "stopping this command stops it. (It also stops "
              "from the phone's Stop control, from `remote "
              "stop`, or from the master switch.)")
        try:
            while ep.listening():
                time.sleep(1)
                if remotemod.stop_requested():
                    print("Stop requested — the endpoint is "
                          "stopping.")
                    break
                fail = ep._gates_fail(switches=switches())
                if fail:
                    print(fail)
                    break
        except KeyboardInterrupt:
            pass
        ep.stop()
        print("The endpoint is stopped.")
        return 0
    if a.op == "stop":
        res = remotemod.request_stop()
        print("The remote session is ended."
              if res.get("session_was_active")
              else "No remote session was active.")
        if res.get("job_was_running"):
            print("The running remote job stops between steps.")
        print("A listener running in the app or in `remote "
              "start` stops on its next check — or turn the "
              "master switch off to kill it at once.")
        return 0
    if a.op == "trigger":
        parts = (a.text or [])
        if len(parts) < 1:
            print("remote trigger needs a job type: "
                  "remote trigger morning-briefing")
            return 2
        res = remotemod.trigger_job(parts[0], source="cli",
                                    switches=switches())
        print(res.get("reason"))
        return 0 if res.get("ran") else 1
    if a.op == "log":
        rows = remotemod.read_log(limit=20)
        if not rows:
            print("No remote triggers yet.")
            return 0
        for row in rows:
            print("%s — %s — %s — %s"
                  % (row.get("time") or "?", row.get("job_type") or "?",
                     row.get("verdict") or "?",
                     row.get("reason") or ""))
        return 0
    print("Unknown remote operation: %s" % a.op)
    return 2


def cmd_room_vision(a):
    """The camera-aware room pipeline — Stage 5 S6.
    status is read-only: the camera switch, the face
    detector, the vision model file, and what the
    pipeline fired. The live pipeline runs in the app's
    seeing loop; this command reports a fresh pipeline
    in the same shape, so it holds no frames and has
    fired nothing — it says so plainly."""
    from tools import room_vision as rvmod
    if a.op == "status":
        vision = rvmod.RoomVision(switches=switches())
        status = vision.status()
        print(status["status"])
        print("The live pipeline runs in the app — this "
              "command holds no frames and has fired "
              "nothing.")
        return 0
    print("Unknown room-vision operation: %s" % a.op)
    return 2


def cmd_graph(a):
    """The memory graph — Stage 2 S7. Read-only except
    rebuild: status shows the counts (the graph is always
    on — Bunny, Nov 11 ~23:55 CST, no switch); person
    shows one person's page built from the graph; values
    shows what the owner cares about, re-derived from
    deterministic signals; rebuild writes the derived graph
    into the nodes + edges tables (SQLite stores only)."""
    from tools import memory_graph as mg

    store = fm.load_memories()
    people = fm.load_people()
    if a.op == "status":
        status = mg.graph_status(store, people)
        print("Memory graph: ON (always on — no switch).")
        if not status.get("ok"):
            print("I could not build the graph (%s)."
                  % status.get("error"))
            return 0
        print("%d people, %d facts, %d places, %d edges "
              "(%d live, %d expired, %d hidden)."
              % (status["people"], status["facts"],
                 status["places"], status["edges"],
                 status["live_edges"], status["expired_edges"],
                 status["hidden_edges"]))
        if status["ambiguous_names"]:
            print("Names with more than one person behind them: %s."
                  % ", ".join(status["ambiguous_names"]))
        db = getattr(store, "db_path", None)
        if db:
            try:
                from tools import memory_sqlite as msql

                nodes, edges = msql.graph_counts(db)
                print("Persisted in the database: %d nodes, %d edges."
                      % (nodes, edges))
            except Exception:
                pass
        else:
            print("This store is JSON, so there is no database "
                  "copy of the graph — it is rebuilt from the "
                  "rows every time it is needed.")
        return 0
    if a.op == "person":
        name = " ".join(a.text or []).strip()
        if not name:
            print("graph person needs a name: graph person Sam")
            return 2
        graph = mg.build_graph(store, people)
        res = mg.resolve_mention(name, graph)
        if res.get("status") == "ambiguous":
            print(mg.ask_question(res))
            return 0
        page = mg.person_page(graph, name)
        if page is None:
            print("I don't know anyone called %s yet — you "
                  "haven't told me about them." % name)
            return 0
        ok, problems = mg.verify_person_page(page, store)
        print(mg.render_person_page(page))
        if not ok:
            print("That page did not verify: %s"
                  % "; ".join(problems))
        return 0
    if a.op == "values":
        values = mg.synthesize_values(store)
        if not values:
            print("Nothing to value yet — no likes or repeated "
                  "topics filed.")
            return 0
        for value in values:
            print("%s — %d rows (score %s)"
                  % (value["value"], value["count"],
                     value["score"]))
        return 0
    if a.op == "rebuild":
        db = getattr(store, "db_path", None)
        if not db:
            print("This store is JSON, so there is no database "
                  "to rebuild the graph into.")
            return 0
        from tools import memory_sqlite as msql

        graph = mg.build_graph(store, people)
        report = msql.save_graph(db, mg.to_storage(graph))
        print(report.get("message") or "Rebuild failed.")
        return 0 if report.get("ok") else 1
    print("Unknown graph operation: %s" % a.op)
    return 2


def cmd_sync(a):
    """Sync between the PC and the phone — Stage 2, S8.

    status: the switch, the staged config, the folders, the
    baseline, and the plain statement that the two-machine
    proof has not happened. config: generate a Syncthing
    config for one machine from the two device IDs and the
    two Tailscale addresses, and stage it under self/sync/
    (nothing is installed here — the staged files are copied
    onto her machines at install time). check: validate a
    config.xml back against the private shape. resolve: run
    the conflict rule across two copies of the trees — a dry
    run by default; --apply writes the canonical copies into
    the PC tree, preserves losing phone edits as dated
    appends, and updates the baseline.
    """
    from tools import sync as syncmod

    if a.op == "status":
        print(syncmod.status_summary(switches=switches()))
        return 0
    if a.op == "config":
        parts = list(a.text or [])
        if len(parts) < 4:
            print("sync config needs the two device IDs and the "
                  "two Tailscale addresses:\n"
                  "  sync config <pc-device-id> <phone-device-id> "
                  "<pc-tail-ip> <phone-tail-ip> [pc|phone]\n"
                  "The device IDs are the Syncthing IDs from each "
                  "machine; the addresses are their Tailscale "
                  "addresses (100.64.0.0/10 only). Nothing is "
                  "installed by this command — it stages the "
                  "config under self/sync/ to copy onto the "
                  "machines.")
            return 2
        role = parts[4] if len(parts) > 4 else "pc"
        ok, xml, ignores, problems = syncmod.generate_config(
            parts[0], parts[1], parts[2], parts[3], role=role)
        if not ok:
            print("I could not generate that config:")
            for problem in problems:
                print("  - %s" % problem)
            return 2
        ok, staged = syncmod.stage_config(xml, ignores, role=role)
        if not ok:
            for line in staged:
                print(line)
            return 1
        print("Staged the Syncthing config for the %s:" % role)
        for path in staged:
            print("  %s" % path)
        print("Copy these onto the %s at install time, next to "
              "Syncthing itself — the config is private by "
              "construction (discovery and relaying off, pinned "
              "Tailscale addresses only), and `sync check` will "
              "verify it back before you use it. The folder "
              "paths in the config are the Wren layout; edit "
              "them if Wren lives somewhere else on that "
              "machine.")
        return 0
    if a.op == "check":
        parts = list(a.text or [])
        if not parts:
            print("sync check needs a config file: "
                  "sync check self/sync/sync-config-pc.xml")
            return 2
        try:
            xml = Path(parts[0]).read_text(encoding="utf-8")
        except OSError:
            print("I could not read %s." % parts[0])
            return 2
        ok, problems = syncmod.validate_config(xml)
        if ok:
            print("Config is private: discovery and relaying off, "
                  "pinned Tailscale addresses only, exactly the "
                  "three sync folders.")
            return 0
        print("That config is NOT private:")
        for problem in problems:
            print("  - %s" % problem)
        return 1
    if a.op == "resolve":
        parts = list(a.text or [])
        if len(parts) < 2:
            print("sync resolve needs two trees:\n"
                  "  sync resolve <pc-tree> <phone-tree> [--apply]\n"
                  "Without --apply it is a dry run — it says what "
                  "would happen and writes nothing. With --apply "
                  "it writes the canonical copies into the PC "
                  "tree, preserves losing phone edits as dated "
                  "appends under self/sync-conflicts/, and "
                  "updates the baseline.")
            return 2
        ok, report = syncmod.resolve_directories(
            parts[0], parts[1], apply=bool(a.apply))
        if not ok:
            print("I could not resolve those trees.")
            return 1
        if not report["applied"]:
            print("Dry run — nothing was written.")
        for key in ("synced", "pending_pc", "pending_phone",
                    "conflicted", "new_pc", "new_phone"):
            names = report[key]
            if names:
                print("%s (%d): %s" % (key, len(names),
                                       ", ".join(names)))
        for entry in report["resolved"]:
            print("  %s" % entry["note"])
        for entry in report["refused"]:
            print("  %s" % entry["note"])
        for entry in report["failed"]:
            print("  FAILED %s: %s" % (entry["file"], entry["note"]))
        return 0 if not report["failed"] else 1
    print("Unknown sync operation: %s" % a.op)
    return 2


def cmd_talk(a):
    s = switches()
    b = blocked()
    if b:
        print(b)
        return 1
    # Hardware swap (tools/hardware.py): the once-per-start
    # fingerprint. Its message prints once, on the first turn
    # after the chip or the graphics card changed — and nothing
    # at all on a healthy start. check_startup returns a dict;
    # only its "message" is shown. Never raises, never blocks
    # the turn.
    try:
        from tools import hardware as _hw
        _hw_result = _hw.check_startup(BASE)
        _hw_message = (_hw_result.get("message")
                       if isinstance(_hw_result, dict) else "")
        if _hw_message:
            print(_hw_message)
    except Exception:
        pass
    # The owner talking is activity: the response window and the
    # real-pause rule read it, so a talk turn resets the pause.
    try:
        from tools import proactive_state as pstate
        pstate.note_owner_activity()
    except Exception:
        pass
    day = _today()
    # The turn is learned and stored BEFORE the brain is called,
    # so a brain failure mid-turn can never lose the owner's words.
    # Loads never crash here: a corrupt memory file was already
    # reported by its loader and starts empty.
    try:
        store = fm.load_memories()
        log = fm.load_corrections()
        people = fm.load_people()
        profile = fm.load_profile()
    except Exception as e:
        print(f"I could not read the memory files ({e}) — starting "
              f"this turn with empty memory. Nothing was deleted, "
              f"and your words below are still saved in the chat log.")
        store = fm.empty_store()
        log = fm.empty_corrections()
        people = fm.empty_people()
        profile = fm.empty_profile()
    # Corrections first, then learning — owner turn, Phase 8.
    # Quick voice notes: a "remember this: ..." turn is stored as
    # a voice note, and "what did I note?" lists them — before any
    # correction or learning runs on the turn.
    from tools import voice_notes as notesmod
    note_result = notesmod.handle_turn(store, a.text, date=day)
    if note_result["action"] in ("stored", "listed"):
        _log_chat("owner", a.text, project=projectmod.current_slug())
        # The confirmation reply is Wren's message to the owner —
        # it gets its own chat row, like every other reply.
        _log_chat("helper", note_result["reply"])
        if note_result["action"] == "stored":
            _try_save(lambda: fm.save_memories(store), "memories")
        print(note_result["reply"])
        return 0
    # Who is talking (V15, #22): the owner says who is talking
    # in plain words ("talking as Violet", "that is me again").
    # A guest turn is never filed as the owner's facts — the
    # speaker below is what learn_turn and correct() receive.
    from tools import speaker as speakermod
    try:
        talker = speakermod.load_talker()
        _changed, _talker_reply = talker.parse_turn(
            a.text, owner_names=speakermod.owner_names(people))
    except Exception:
        talker = speakermod.TalkerTracker()
        _changed, _talker_reply = False, ""
    _speaker = talker.speaker_for_learn()
    # Trust (Nov 15): who is talking, for the doors — the
    # owner, a named person, or a guest. The doors need the
    # NAME, not just "guest": a trusted Violet and a stranger
    # Sam are both "guest" to learn_turn, and opposite to
    # trust. A name is just a claim, so the guard treats any
    # named person who is not on the list as unknown.
    _trust_speaker = ("owner" if talker.is_owner()
                      else (talker.name or "guest"))
    if _changed:
        _log_chat("owner", a.text, project=projectmod.current_slug())
        # Trust (Nov 15): a named person Wren doesn't know yet
        # gets the ask — never auto-trusted. The question rides
        # on the talker-change reply, so the owner hears it
        # while the new person is right there.
        try:
            from tools import trust as _trustmod
            if talker.role == "named other" and talker.name:
                _q = _trustmod.maybe_propose(talker.name, base=BASE)
                if _q:
                    _talker_reply = _talker_reply + " " + _q
        except Exception:
            pass
        _log_chat("helper", _talker_reply)
        try:
            speakermod.save_talker(talker)
        except Exception:
            pass
        print(_talker_reply)
        return 0
    # Command branches (V15): briefing, reply drafting, chores,
    # skill requests, people questions, past-talk — answered
    # deterministically, before any correction or learning runs
    # on the turn, so a command is never filed as a fact.
    _cmd_reply = _handle_command_turn(
        a.text, store, people, profile, day, s, speaker=_trust_speaker)
    if _cmd_reply is not None:
        _log_chat("owner", a.text, project=projectmod.current_slug())
        _log_chat("helper", _cmd_reply)
        print(_cmd_reply)
        return 0
    # Introductions (Fix 4): explicit introductions record the
    # person, so the next turn knows who this is. Every intro in
    # the turn is filed (Fix 5: two people, one turn), before
    # the correction pass on purpose: the correction parser
    # consumes a name statement as an identity correction and
    # returns early, so detection after it would never see the
    # introduction. Only explicit phrasing counts — a passing
    # mention never creates a record. Never breaks a reply.
    # Guest turns never file people either.
    try:
        if _speaker == "owner":
            for _name, _role, _note in fm.detect_introductions(a.text):
                fm.remember_person(people, _name, note=_note,
                                   speaker_role=_role, date=day)
            _try_save(lambda: fm.save_people(people), "people")
    except Exception:
        pass
    try:
        corr = fm.correct(store, a.text, speaker=_speaker, date=day,
                          last_cited_ids=_load_last_cited(), log=log,
                          people=people, profile=profile)
    except Exception as e:
        print(f"I had trouble sorting out what you just told me for "
              f"memory ({e}) — your words are still written in the "
              f"chat log, nothing was lost, and I will try again "
              f"with them in the next review.")
        corr = {}
    _log_chat("owner", a.text, project=projectmod.current_slug())
    _try_save(lambda: dayreview.mark_processed(
        {"date": day, "speaker": "owner", "text": a.text}),
        "the list of handled turns")
    if corr.get("reply_text"):
        # A teaching turn still teaches — but only a teaching turn:
        # a correction reply's content is already stored by the
        # correction itself, and storing the raw sentence as well
        # would double-count it (a correction test caught this).
        learned = {"stored": None}
        if corr.get("teaching"):
            try:
                learned = fm.learn_turn(store, a.text, speaker=_speaker,
                                        date=day, log=log, profile=profile,
                                        people=people)
            except Exception as e:
                print(f"I could not store what you just told me in memory "
                      f"({e}) — your words are still written in the chat log, "
                      f"nothing was lost.")
                learned = {"stored": None}
            # Relationship record (Stage 5 S1): a teaching turn
            # still carries a tone — judged, never guessed.
            try:
                from tools import relationship as relmod
                relmod.record_owner_turn(
                    a.text, "owner turn (CLI)", _speaker,
                    s.get("memory_write", True), base=BASE, today=day,
                    memory_store=store)
            except Exception:
                pass
        _try_save(lambda: fm.save_memories(store), "memories")
        _try_save(lambda: fm.save_corrections(log), "corrections")
        _try_save(lambda: fm.save_people(people), "people")
        if profile.get("words"):
            _try_save(lambda: fm.save_profile(profile),
                      "the learned importance profile")
        try:
            _soak_after_turn(a.text, True, day)
        except Exception:
            pass  # the soak hook already guards itself; never break a reply
        # Middle-way forget fix (2026-11-12): a teaching turn
        # about a forgotten topic is held back by learn_turn —
        # the ask-back rides on the reply, in plain words.
        _reply = corr["reply_text"]
        if learned.get("ask_back"):
            _reply = _reply + " " + learned["ask_back"]
        _log_chat("helper", _reply)
        print(_reply)
        return 0
    # memory_write OFF means nothing is filed this turn — the
    # words are still in the chat log, just not in memory.
    if s.get("memory_write", True):
        try:
            learned = fm.learn_turn(store, a.text, speaker=_speaker,
                                    date=day, log=log, profile=profile,
                                    people=people)
        except Exception as e:
            print(f"I could not store what you just told me in memory "
                  f"({e}) — your words are still written in the chat log, "
                  f"nothing was lost.")
            learned = {"stored": None}
        # Open loop from talk (Phase 3 fix round, GAP 3): a
        # turn stating an unfinished task, worry or promise
        # files the loop row through the same writer the
        # `memory add open_loop` command uses — owner only,
        # memory_write on only. The store is saved just below.
        if _speaker == "owner":
            try:
                _loop = fm.detect_open_loop(a.text)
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
            a.text, "owner turn (CLI)", _speaker,
            s.get("memory_write", True), base=BASE, today=day,
            memory_store=store)
    except Exception:
        pass
    _try_save(lambda: fm.save_memories(store), "memories")
    _try_save(lambda: fm.save_corrections(log), "corrections")
    _try_save(lambda: fm.save_people(people), "people")
    try:
        r = brain.route("chat")
    except Exception as e:
        print(f"I could not check which brain model to use ({e}) — "
              f"carrying on without a brain for this reply.")
        r = {"model": None}
    # Live memories as context (abstain = no context, never a guess).
    prompt = a.text
    used_ids = []
    letter_rows = []
    # memory_recall OFF means the reply uses no memory rows and
    # no history look-back — the brain answers from the turn
    # alone, and says it does not know when it does not.
    if r["model"] and s.get("memory_recall", True):
        try:
            # The vector leg, wired in (V40): the talk turn
            # searches by meaning as well as words — a missing
            # or broken embedder falls back to the keyword +
            # graph search this has always done, never a crash.
            hits = vs.talk_recall(store, a.text,
                                  top_k=brain.talk_memory_top_k(r),
                                  people=people)
        except Exception as e:
            print(f"I could not search memory for this reply ({e}) — "
                  f"answering without it, nothing was lost.")
            hits = []
        if hits:
            lines = [fm.memory_block_line(h["row"]) for h in hits]
            prompt = fm.format_memory_block(lines, a.text,
                                            has_rows=True)
            used_ids = [h["row"]["id"] for h in hits]
            letter_rows = [h["row"] for h in hits
                         if fm.is_letter_row(h["row"])]
        # Voice notes: a later turn recalling a note's topic gets
        # the note's own wording ("From a voice note on <date>:"),
        # and recalling one counts as using it, like other memory.
        try:
            note_lines = notesmod.notes_for_reply(
                store, a.text, profile=profile, date=day)
        except Exception:
            note_lines = []
        if note_lines:
            base = lines if hits else []
            prompt = fm.format_memory_block(base + note_lines, a.text,
                                            has_rows=bool(hits))
        # Full-history look-back (2026-11-09): when the owner asks
        # about the past, or names a known person or project, search
        # the whole saved conversation for the exact turns — the
        # memory rows are distilled facts, the log is the words
        # themselves. Only a few turns, labelled as conversation,
        # never as memory rows. Ordinary chat never triggers it, so
        # replies stay fast. Guarded like everything else in this
        # block: a failure here never breaks the reply.
        try:
            _history = history_search.history_block_for_turn(
                a.text,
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
        _identity = fm.identity_context(people, a.text)
    except Exception:
        _identity = ""
    if _identity:
        prompt = _identity + "\n\n" + prompt
    # Current-project note: always in context, outside the top-k
    # count — the model sees what it is working on right now even
    # when retrieval pulls rows from another project. Applied AFTER
    # the memory blocks above, because they rebuild the prompt from
    # a.text and would drop it. The note is kept current by the
    # separate extraction pass after the reply (see below), not by
    # an instruction in this prompt — the main reply is never told
    # to emit NOTE: lines and never constrained.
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
    # prompt, never trimmed to zero. Guarded like everything
    # else here — a failure leaves the prompt as it was.
    try:
        from tools import memory_tiers as tiersmod
        from tools import persona as personamod
        from tools import capabilities as capmod
        _tier = personamod.kernel_tier(
            r.get("tier") if isinstance(r, dict) else None)
        # Self-summary guide (V28, item 9): same steering as
        # the GUI talk path — the tone picks among the kernel's
        # three fixed style lines, never a summary line in the
        # prompt on an ordinary turn. An empty summary leaves
        # the tier's own style, exactly as before.
        _style = None
        try:
            from tools import self_guide as _guidemod
            _steer = _guidemod.steer(a.text, tier=_tier, switches=s,
                                     base=BASE)
            _style = _steer.get("tone")
        except Exception:
            _style = None
        _profile_block = tiersmod.build_profile_block(profile, tier=_tier)
        # Situation model (Nov 21, deeper understanding,
        # direction 1): what is going on, in plain lines, rides
        # in the brain's context — the record is re-injected
        # every turn. Empty when nothing is recorded. Guarded.
        try:
            from tools import dialogue_state as _dsmod
            _situation_block = _dsmod.situation_text(base=BASE)
        except Exception:
            _situation_block = ""
        # Day ahead (V40.10, Gate 4): one line — the next
        # event only ("Next: dentist, 2pm") — in the trimmable
        # context region beside the situation, shedding before
        # kernel/request like any other context line. Empty
        # when there is nothing next. Guarded.
        try:
            from tools import calendar as _calmod
            _day_ahead = _calmod.day_ahead_line(base=BASE)
        except Exception:
            _day_ahead = ""
        # Looking out for Bunny (V40.10, human-like idea 8):
        # one plain care line when her words say she is tired,
        # upset, or confused — a fact for the brain, never
        # words to read out. Empty when there is no signal.
        # Guarded.
        try:
            from tools import care as _caremod
            _care_line = _caremod.care_line(a.text)
        except Exception:
            _care_line = ""
        # Shared moments (V40.10, human-like idea 5): the
        # most recent shared story, as one "remember when..."
        # line. Empty when there is no shared moment yet.
        # Guarded.
        try:
            from tools import shared_moments as _smmod
            _story_line = _smmod.story_line(base=BASE)
        except Exception:
            _story_line = ""
        # User model (Nov 21, deeper understanding, direction
        # 1): relationships + past corrections, from the people
        # book and the corrections log. Guarded.
        try:
            _user_model_block = tiersmod.build_user_model_block(
                people, log, tier=_tier, store=fm.load_memories())
        except Exception:
            _user_model_block = ""
        # Capability list (audit gap 2): the brain reads its own
        # switches — what is on, what is off, what it never does,
        # and the two ways of thinking — from the live switch
        # list, never a hard-coded guess.
        try:
            _caps = capmod.build_capabilities_summary(
                s, compact=(_tier == "low"), relationship_base=BASE)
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
            _prefs_block = _prefsmod.preferences_block(base=BASE)
        except Exception:
            _prefs_block = ""
        # Trust (Nov 15): who is safe and who is not rides in
        # the brain's prompt beside the standing likes, so the
        # brain knows without being told again.
        try:
            from tools import trust as _trustmod
            _trust_block = _trustmod.trust_block(base=BASE)
        except Exception:
            _trust_block = ""
        _kernel = personamod.build_prompt(tier=_tier, capabilities=_caps,
                                          style=_style,
                                          app_name=fm.app_name(store),
                                          nickname=fm.app_nickname(store))
        prompt = _kernel + ("\n\n" + _profile_block if _profile_block else "") + ("\n\n" + _situation_block if _situation_block else "") + ("\n\n" + _day_ahead if _day_ahead else "") + ("\n\n" + _care_line if _care_line else "") + ("\n\n" + _story_line if _story_line else "") + ("\n\n" + _user_model_block if _user_model_block else "") + ("\n\n" + _prefs_block if _prefs_block else "") + ("\n\n" + _trust_block if _trust_block else "") + "\n\n" + prompt
    except Exception:
        pass
    # Do-channel observation (V36): something the do-channel
    # just did for this turn rides in the talk prompt, so the
    # (ungrammared) talk reply reports it in its own words.
    # The stash is keyed by the turn text — a stash from a
    # turn that never reaches here is dropped, never leaked
    # into a later turn.
    try:
        from tools import do_channel as _domod
        _do_obs, _do_action, _do_ok = \
            _domod.take_observation_with_action(a.text)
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
    # from real state. Same as the GUI talk path (gui/chat.py).
    try:
        from tools import activity as _actmod
        _act_prompt = _actmod.take_for_turn(a.text)
    except Exception:
        _act_prompt = None
    if _act_prompt:
        prompt = _act_prompt + "\n\n" + prompt
    _save_last_cited(used_ids)
    reply_text = ""
    # Multi-part record for the run log (fixer #6): set where
    # the generation result is in scope, read where the helper
    # row is logged. None for a single-shot reply or a rule
    # reply — the log only carries legs when the answer
    # actually ran continuation passes.
    reply_legs = None
    # V34: did a real model answer this turn? The wonder
    # retirement below mirrors the GUI chat turn — only a brain
    # that loaded and answered closes the brain-pick loop.
    _model_answered = False
    if r["model"]:
        # Status line, not Wren's words: which model is
        # generating. Plain words, no brackets (V40.7).
        print(f"Routed to {r['model']} — generating with the "
              f"local runner; if generation fails, that failure is "
              f"reported, not replaced with a rule reply.")
        try:
            # No max_tokens cap here: the tier's full output
            # reserve applies, and a long answer that still hits
            # it is finished by the runner's continuation loop
            # (the merged text comes back whole). The old
            # max_tokens=200 cap cut long answers off at ~150
            # words before the reserve was ever reached.
            # Progress (Finding 7): a long answer once ran 44
            # minutes showing nothing at all. The runner reports
            # after each chunk lands; this prints only when the
            # answer is actually long (more than one chunk, or
            # over 30 seconds), so a quick reply stays quiet.
            # To stderr, so stdout stays the reply itself.
            def _talk_progress(p):
                if p["parts"] > 1 or p["elapsed_seconds"] > 30:
                    elapsed = p["elapsed_seconds"]
                    if elapsed >= 60:
                        when = "%dm %02ds" % (int(elapsed // 60),
                                              int(elapsed % 60))
                    else:
                        when = "%ds" % int(elapsed)
                    print("Still thinking… part %d, ~%d words so far, "
                          "%s elapsed."
                          % (p["parts"], p["words"], when),
                          file=sys.stderr, flush=True)

            # Message delivery (V40.10): undelivered messages
            # for the person speaking, and for the owner at
            # conversation start, go at the TOP of the brain's
            # prompt — prepended last, so no later block
            # rebuilds over them, and never through general
            # retrieval (which leaked Violet's message to Sam
            # in the Dec 7 test). The shown entries are settled
            # against the reply below, once it is final.
            _delivery_block, _delivery_shown = "", []
            try:
                from tools import message_delivery as _mdmod
                _delivery_block, _delivery_shown = \
                    _mdmod.delivery_for_turn(
                        a.text, speaker_name=_trust_speaker,
                        speaker_is_owner=talker.is_owner(),
                        base=BASE,
                        owner_names=speakermod.owner_names(people))
            except Exception:
                _delivery_block, _delivery_shown = "", []
            if _delivery_block:
                prompt = _delivery_block + "\n\n" + prompt
            # Already-did-it door (V40.10): same shape as the GUI
            # chat path — has Wren already done this same thing,
            # for the owner, in this same situation, inside the
            # hour, and did it work? Then the brain gets the
            # fact (1 line, stashed at the top of the prompt)
            # and phrases the answer in its own words instead
            # of doing it again. An uncertain match is phrased
            # as a question. An explicit redo bypasses the door.
            # The door is a prompt fact, never a refusal.
            try:
                from tools import action_ledger as _ledgermod
                _redo = bool(
                    re.search(
                        r"\b(do it again|again|one more time|redo|"
                        r"repeat (that|it|that one))\b",
                        a.text, re.I))
                _status, _entry = _ledgermod.already_did(
                    base=BASE, action=a.text, canonical=a.text,
                    for_whom="owner", context=a.text, force=_redo)
                if _status in ("match", "uncertain"):
                    _fact = _ledgermod.stash_fact(
                        _entry, uncertain=(_status == "uncertain"))
                    if _fact:
                        prompt = _fact + "\n\n" + prompt
            except Exception:
                pass
            g = brain.generate("chat", prompt,
                               on_progress=_talk_progress,
                               allow_request_split=True)
        except KeyboardInterrupt:
            # Ctrl+C is the CLI stop: tell the runner to stop
            # (the in-flight read unwinds promptly), say so
            # plainly, and throw the partial reply away. The
            # owner's words were already saved before the brain
            # was called, so talking again loses nothing.
            from tools import runner as _runner
            _runner.request_stop()
            g = {"ok": False, "stopped": True,
                 "error": "stopped by the owner"}
        except Exception as e:
            g = {"ok": False,
                 "error": "the brain call itself failed (%s)" % e}
        if g["ok"]:
            _model_answered = True
            # Identity guard (V37): the small brain sometimes
            # takes the owner's name as its own ("Hi, I'm
            # Bunny") — correct the self-claim to Wren's current
            # name before the reply is shown or saved. Inactive
            # when no owner name is known. Same guard as the GUI
            # chat path (gui/chat.py) and the voice reply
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
            # or saved. Same grounded set as the GUI chat path.
            try:
                _guarded2, _fired2, _findings2 = \
                    _idguard.guard_ungrounded(
                        g["text"], a.text, [prompt],
                        _lookup_ran, lookup_text=_lookup_text,
                        log_path=str(BASE / "runs"
                                     / "guard-firings.jsonl"))
                if _fired2:
                    g = dict(g, text=_guarded2)
            except Exception:
                pass
            # Checker-gated self-reflection (Nov 21, direction
            # 5): the reply's claims about the owner, checked
            # against live memory rows — one re-prompt at most,
            # then a plain fallback that quotes the memory row.
            # The CLI is the owner's terminal, so every turn
            # here is an owner turn.
            try:
                _reflected, _did_reflect = _idguard.reflect_reply(
                    g["text"], prompt, store, people,
                    lambda p: brain.generate(
                        "chat", p, allow_request_split=True),
                    speaker_name=fm.owner_name(people, store),
                    lookup_text=_lookup_text,
                    grounded_texts=[prompt],
                    user_text=a.text)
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
            # checker-gated reflection; same shape as the GUI
            # chat path (gui/chat.py).
            try:
                _identity_fixed, _did_fix_identity = \
                    _idguard.reflect_identity_only(
                        g["text"], prompt, a.text,
                        lambda p: brain.generate(
                            "chat", p, allow_request_split=True),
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
            # GUI chat path (gui/chat.py).
            try:
                _stripped, _did_strip = \
                    _idguard.strip_unasked_identity(
                        g["text"], a.text,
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
                        g["text"], a.text, [prompt],
                        _lookup_ran, lookup_text=_lookup_text,
                        log_path=str(BASE / "runs"
                                     / "guard-firings.jsonl"))
                if _fired3:
                    g = dict(g, text=_guarded3)
            except Exception:
                pass
            # The reply may end with NOTE: / QUESTION: lines the
            # brain put there for the project note (see
            # tools/project_note.py): only grounded ones are
            # written, the lines themselves never reach the
            # owner — the clean reply is what is shown and saved.
            # Then the separate extraction pass (V10): AFTER the
            # reply is shown, a short constrained call on the
            # smallest brain reads the owner's words + the reply
            # and pulls out any decisions the reply's own NOTE:
            # lines missed. The main reply was never told to emit
            # NOTE: lines and never constrained — the extraction
            # is what keeps the note current. Both paths write
            # through the same grounding check, and a decision
            # found by both is confirmed once.
            try:
                clean_reply, noted = projectmod.apply_note_updates(
                    a.text, g["text"])
            except Exception:
                clean_reply, noted = g["text"], []
            # The learn offer (V37, no canned replies): the offer
            # is the BRAIN's own words now, taught in the talk
            # prompt (capabilities WHEN_TO_USE) — offer_to_learn
            # is a pass-through that returns the reply unchanged
            # and appends nothing. The call stays so both talk
            # paths keep one place for the learn-offer behaviour.
            reply_text = learnmod.offer_to_learn(clean_reply,
                                                 surface="cli")
            # Deterministic letter provenance (V22 re-test, Nov 13):
            # the model does not reliably say a letter-learned
            # fact came from a letter, so the reply itself says
            # so — but only when a letter row was actually used
            # (the helper checks the content overlap), and only
            # on a model reply: this branch runs only when the
            # brain answered. The sentence is printed AND logged
            # with the reply, never added after the fact.
            reply_text = fm.append_letter_provenance(
                reply_text, letter_rows,
                owner=fm.owner_name(people, store))
            # Message delivery (V40.10): settle the messages
            # shown in this turn's prompt against the final
            # reply — said it means delivered (once-only,
            # ledgered); a plain refusal to pass it on means
            # declined, with the reason from the reply itself;
            # anything else stays waiting.
            try:
                from tools import message_delivery as _mdmod
                _mdmod.settle_after_reply(
                    reply_text, _delivery_shown, base=BASE)
            except Exception:
                pass
            print(reply_text)
            try:
                if switches().get("project_note_extract") and \
                        projectmod.current_slug():
                    try:
                        _title = (projectmod.load_note().get("title")
                                  or "")
                    except Exception:
                        _title = ""
                    _extracted = note_extract.extract_updates(
                        a.text, clean_reply, _title)
                    _written2 = projectmod.write_note_updates(
                        a.text, _extracted)
                    _seen = {(k, t) for k, t in noted}
                    noted = noted + [(k, t) for k, t in _written2
                                     if (k, t) not in _seen]
            except Exception:
                pass
            for _kind, _text in noted:
                if _kind == "done":
                    print("Finished with this project — set aside.")
                else:
                    print("Noted on the project note: %s" % _text)
            try:
                for rid in used_ids:
                    # Signal 1 (recall/use): a row cited in the reply
                    # teaches the judge its topic words matter.
                    fm.note_recall(store, rid, profile, date=day)
            except Exception:
                pass
            _try_save(lambda: fm.save_memories(store), "memories")
            if profile.get("words"):
                _try_save(lambda: fm.save_profile(profile),
                          "the learned importance profile")
            if g.get("continuations_used"):
                print(f"The reply was finished across "
                      f"{g['continuations_used']} continuation "
                      f"pass(es) — the text above is the whole "
                      f"answer.")
                reply_legs = {
                    "count": len(g.get("leg_sizes") or []),
                    "chars": list(g.get("leg_sizes") or []),
                }
            if g.get("truncated") and not g.get("ran_out_of_room"):
                print("The reply hit the output limit and may be "
                      "incomplete.")
        elif g.get("stopped"):
            # Stopped, not failed: the partial reply is thrown
            # away, nothing is faked, and the owner just talks
            # again — the words are already saved.
            from tools import runner as _runner
            print(_runner.STOPPED_TEXT)
            reply_text = _runner.STOPPED_TEXT
        else:
            # The brain could not answer. Say so in plain human
            # wording (V40.7): no model name, no error code, no
            # raw error text — and no parroting of the owner's
            # words. The turn is already safe in memory (stored
            # before the brain was called), so nothing was lost.
            print("The brain could not answer that — something "
                  "went wrong on my side. Your words are already "
                  "saved in memory, nothing was lost. Say it again "
                  "to try again.")
            reply_text = ("The brain could not answer that — "
                          "something went wrong on my side. Your "
                          "words are already saved in memory, "
                          "nothing was lost. Say it again to try "
                          "again.")
    else:
        # No brain loaded: the plain message, with no brackets
        # and no parroting of the owner's words (V40.7).
        print("no brain is loaded, you have to load an LLM")
        reply_text = "no brain is loaded, you have to load an LLM"
    if reply_text:
        # Proactive learning (Bunny, 2026-11-09 ~21:37 CST; V37,
        # no canned replies): the offer to look something up or
        # be taught is the BRAIN's own words now, taught in the
        # talk prompt (capabilities WHEN_TO_USE) — offer_to_learn
        # is a pass-through that returns the reply unchanged and
        # appends nothing.
        reply_text = learnmod.offer_to_learn(reply_text, surface="cli")
        # Middle-way forget fix (2026-11-12): a held-back
        # re-learn asks her in the chat reply, in plain words —
        # naming the topic, never the forgotten fact.
        if learned.get("ask_back"):
            reply_text = reply_text + " " + learned["ask_back"]
        _log_chat("helper", reply_text, legs=reply_legs)
    # V34 wonder retirement (CLI): the same wiring the GUI chat
    # turn has — a brain that loaded and answered closes the
    # brain-pick loop, so the wonder about it is stale from this
    # turn on. It is retired BEFORE the next curiosity is offered
    # below, so the same question never shows again on the turn
    # that proves the brain works. Never breaks the turn: any
    # failure here is swallowed.
    if _model_answered:
        try:
            curiosity.resolve_open_loop(
                curiosity.BRAIN_PICK_MATCH,
                "A brain is loaded and answering.",
                store=store)
        except Exception:
            pass
    # At most one curiosity, offered never pushed.
    try:
        cur = curiosity.next_curiosity()
    except Exception as e:
        print(f"I could not check for open curiosities ({e}) — "
              f"carrying on without one.")
        cur = None
    if cur:
        # The offered curiosity is Wren speaking to the owner,
        # so the BRAIN asks it, in its own words (V40.7) — the
        # row supplies the topic/fact, not the sentence. The
        # brain's words are printed and logged, and the row is
        # marked asked only when the brain actually said
        # something — a silence leaves the curiosity to be
        # offered again when a brain is loaded, the same rule
        # as the GUI chat turn.
        _spoken = ""
        try:
            from gui import chat as _chatmod
            _topic = (cur.get("topic") or "").strip()
            _spark = (cur.get("spark") or cur.get("question")
                      or "").strip()
            _facts = _topic
            if _spark and _spark.lower() not in _topic.lower():
                _facts = "%s — %s" % (_topic, _spark)
            _spoken = _chatmod.phrase_in_own_words("curiosity",
                                                   _facts)
        except Exception:
            _spoken = ""
        if _spoken:
            print(_spoken)
            _log_chat("helper", _spoken)
            # V34: a spoken wonder is never offered again —
            # mark it asked so next_curiosity() skips it next
            # turn. The row stays open, so the owner can still
            # answer it later.
            try:
                curiosity.mark_asked(cur.get("id"))
            except Exception:
                pass
    # Reminders (V6): one quiet block after the reply, never a
    # popup. reminder_lines() itself returns nothing when master
    # is off, or the reminders switch is off.
    try:
        _lines = trackermod.reminder_lines()
    except Exception:
        _lines = []
    if _lines:
        print("Reminders:")
        for _line in _lines:
            print("  " + _line)
        _log_chat("helper", "Reminders:\n" + "\n".join(_lines))
    # No capabilities blurb is appended to talk replies: the reply
    # ends at the reply. What Wren can do is in the prompt itself
    # (the capability list in the persona kernel, audit gap 2),
    # and "what can you do?" is answered deterministically from
    # the live switch list in _handle_command_turn.
    try:
        _soak_after_turn(a.text, learned.get("stored") is not None, day)
    except Exception:
        pass  # the soak hook already guards itself; never break a reply
    # Mem0-style memory (V40.7 Slice 3, item H): after the
    # reply, in a daemon thread — never in the reply path.
    # The gate stops chit-chat before any extraction, and the
    # extraction itself is rule-based (no model call, so the
    # thread never contends with the talk brain). Same as the
    # GUI talk path (gui/chat.py).
    try:
        if s.get("memory_write", True):
            from tools import memory_extract as _mxmod
            _mxmod.schedule_after_reply(a.text, base=BASE)
    except Exception:
        pass
    # Save the learned profile once, at the end of the command
    # (signal 2 bumps from learn_turn live here).
    if profile.get("words"):
        _try_save(lambda: fm.save_profile(profile),
                  "the learned importance profile")
    # Situation model (Phase 2 fix round, D18): same as the GUI —
    # a plain brain turn recorded nothing, so "what" went stale
    # after any brain turn. Record this completed turn when a
    # real model answered it; a turn already recorded by a door
    # or a do-channel action is left alone. a.text is a plain
    # string here (the talk parser takes one "text" argument),
    # NOT a word list — " ".join() on a string spaces its
    # characters, and the spaced text is what got stored as
    # "what" (found live in the E5 run, Nov 21: the door echoed
    # "W h a t d i d I ..." back). A list is joined, a string
    # is used as-is.
    if _model_answered and reply_text:
        try:
            from tools import dialogue_state as _dsmod
            _talk_text = (a.text if isinstance(a.text, str)
                          else " ".join(a.text or []))
            _dsmod.record_talk_turn(
                _talk_text, reply_text, base=BASE)
        except Exception:
            pass
        # Action ledger (V40.10): same proof as the GUI — a real
        # model answer is one thing Wren did, so the
        # already-did-it door can match a repeat of the same ask
        # later. One record per reply; the request text is the
        # context, matching the do-channel writer's context for
        # the same ask.
        try:
            from tools import action_ledger as _ledgermod
            _talk_text = (a.text if isinstance(a.text, str)
                          else " ".join(a.text or []))
            _ledgermod.record(
                base=BASE, action="talk reply",
                canonical=reply_text, said=reply_text, did="spoke",
                for_whom="owner", context=_talk_text,
                source="asked", outcome="ok")
        except Exception:
            pass
    return 0


def cmd_voice(a):
    from tools import voice as voicemod
    if a.op == "status":
        st = voicemod.voice_status()
        print(f"Voice: {'ON' if st['voice'] else 'OFF'}; "
              f"duplex listening: {'ON' if st['duplex_listening'] else 'OFF'}; "
              f"voice separation: {'ON' if voicemod.voice_session_enabled() else 'OFF'}")
        if st["blocked_reason"]:
            print(f"  {st['blocked_reason']}")
        if st["duplex_blocked_reason"]:
            print(f"  duplex: {st['duplex_blocked_reason']}")
        if voicemod.voice_session_enabled():
            sreason = voicemod.voice_session_ready()
            if not sreason:
                print("  voice separation: ready (sherpa-onnx + TitaNet-small model found)")
            else:
                print(f"  voice separation: {sreason}")
        print(f"  speech engine: {st['tts_engine']}"
              + (f" — {st['tts_reason']}" if st["tts_reason"] else ""))
        print(f"  listening: "
              + (st["stt_reason"] or "Vosk + microphone library ready"))
        print(f"  hands-free mode: {st['handsfree_mode']} "
              f"(off — start it from the Chat tab or with: "
              f"voice handsfree)")
        print(f"  Vosk model folder: {st['vosk_model']}")
        if st["piper_voice"]:
            print(f"  Piper voice model: {st['piper_voice']}")
        print("  Headphones recommended for duplex listening — "
              "through speakers my own voice may feed back into "
              "the microphone (echo). Speaker duplex is limited "
              "until a real-machine test shows it clean.")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "on":
        voicemod.set_voice(True)
        print("Voice is ON — listen with: voice listen "
              "(stop any time with Ctrl-C).")
        return 0
    if a.op == "off":
        voicemod.set_voice(False)
        print("Voice is OFF.")
        return 0
    if a.op == "duplex-on":
        voicemod.set_duplex(True)
        print("Duplex listening is ON — I will finish what I am "
              "saying while listening, then answer what you said. "
              "Headphones recommended; speaker mode is limited by echo.")
        return 0
    if a.op == "duplex-off":
        voicemod.set_duplex(False)
        print("Duplex listening is OFF — I will listen, then speak, "
              "one at a time.")
        return 0
    if a.op == "session-on":
        voicemod.set_voice_session(True)
        reason = voicemod.voice_session_ready()
        if reason:
            print("Voice separation is ON — but it cannot run yet: "
                  + reason)
        else:
            print("Voice separation is ON — the next voice listen will "
                  "tell voices apart as Guest Voice 1, 2, 3 for that "
                  "session only, and forget them when it ends.")
        return 0
    if a.op == "session-off":
        voicemod.set_voice_session(False)
        print("Voice separation is OFF — heard phrases will not be "
              "labelled by voice.")
        return 0
    if a.op == "listen":
        reason = voicemod.voice_blocked_reason()
        if reason:
            print(reason)
            return 1
        st = voicemod.voice_status()
        if st["stt_reason"]:
            print(st["stt_reason"])
            return 1
        if st["tts_reason"]:
            print(st["tts_reason"])
            return 1
        duplex = voicemod.duplex_enabled()
        if duplex:
            dreason = voicemod.duplex_status()
            if dreason:
                print(dreason)
                return 1
            _risk, label = voicemod.assess_echo_risk(
                True if a.headphones else False if a.speakers else None)
            print(f"Duplex listening is ON — {label}")
        else:
            print("Listening — speak, and I will answer out loud. "
                  "Stop any time with Ctrl-C; the microphone closes "
                  "when the loop stops.")
        headphones = True if a.headphones else False if a.speakers else None

        # Voice separation (ported from Neuro Sentin PC): when the
        # switch is on, start a session for this listen — voices are
        # told apart live as Guest Voice 1, 2, 3 and forgotten when
        # the loop ends. When the backend is missing the loop still
        # runs, just without labels, and says so plainly.
        session = None
        embed_fn = None
        if voicemod.voice_session_enabled():
            session, embed_fn, sreason = voicemod.start_voice_session()
            if session is not None:
                print("Voice separation is ON for this listen — voices "
                      "will be told apart as Guest Voice 1, 2, 3 for "
                      "this session only, and forgotten when it ends.")
            else:
                print(sreason + " Listening without separation.")

        # Stage 5 S7 (owner recognition): the listen loop is
        # device input — the owner started it on their own PC —
        # so a heard phrase counts as the owner unless the
        # talker or a bound voice says otherwise, and an
        # "it's me" binds this session's voice to the owner.
        # The coordinator owns no session of its own: the
        # separator above is its voice session, and the
        # talker is loaded from self/talker.json per phrase.
        from tools import owner_recognition as ownmod
        owner_rec = ownmod.OwnerRecognition(separator=session)
        _binding_reply = [None]

        def _listen(timeout):
            if session is not None:
                ok, text, why, wav = voicemod.listen_once_with_audio(timeout)
                if ok:
                    label, _detail = voicemod.label_heard_phrase(
                        session, embed_fn, wav)
                    heard = owner_rec.hear(text, label=label,
                                           source="cli_listen")
                    _binding_reply[0] = heard.get("reply")
                    shown = heard.get("display") or label
                    if shown and shown != "uncertain":
                        print(f"Heard ({shown}): {text}")
                    else:
                        print(f"Heard: {text}")
                    # The day review learns only from "owner"
                    # rows, so a guest phrase is logged as a
                    # guest — never filed as the owner's facts.
                    _log_chat(heard.get("speaker") or "owner", text)
                elif why:
                    print(why)
                return ok, text, why
            ok, text, why = voicemod.listen_once(timeout)
            if ok:
                heard = owner_rec.hear(text, label=None,
                                       source="cli_listen")
                _binding_reply[0] = heard.get("reply")
                print(f"Heard: {text}")
                _log_chat(heard.get("speaker") or "owner", text)
            elif why:
                print(why)
            return ok, text, why

        def _reply(text):
            # A binding turn ("it's me") is answered by the
            # confirmation, never sent to the brain as a
            # question.
            if _binding_reply[0] is not None:
                reply = _binding_reply[0]
                _binding_reply[0] = None
            else:
                reply = voicemod._brain_reply(text)
            print(reply)
            _log_chat("helper", reply)
            return reply

        loop = voicemod.VoiceLoop(
            listen_fn=_listen, reply_fn=_reply, headphones=headphones,
            listen_timeout=5.0, log_fn=_log_chat)
        try:
            summary = loop.run(
                max_turns=getattr(a, "turns", None))
        except KeyboardInterrupt:
            loop.stop()
            summary = {"turns": loop.turns, "heard": loop.heard,
                       "spoken": loop.spoken,
                       "stopped_reason": "stopped (Ctrl-C)"}
            _log_chat("helper", summary["stopped_reason"])
        if session is not None:
            cleared = session.end_session()
            print(f"Voice session ended — {cleared} voice(s) forgotten. "
                  "Nothing about who spoke was saved.")
        print(f"Voice loop stopped ({summary['stopped_reason']}) — "
              f"{summary['turns']} turn(s). The microphone is closed.")
        return 0
    if a.op == "handsfree":
        reason = voicemod.voice_blocked_reason()
        if reason:
            print(reason)
            return 1
        st = voicemod.voice_status()
        if st["stt_reason"]:
            print(st["stt_reason"])
            return 1
        if st["tts_reason"]:
            print(st["tts_reason"])
            return 1
        duplex = voicemod.duplex_enabled()
        if duplex:
            dreason = voicemod.duplex_status()
            if dreason:
                print(dreason)
                return 1
            _risk, label = voicemod.assess_echo_risk(
                True if a.headphones else False if a.speakers else None)
            print(f"Duplex listening is ON — {label}")
        voicemod.set_handsfree_mode(a.mode)
        voicemod.set_handsfree(True)
        seconds = 5 if a.mode == "5s" else 7
        print(f"Hands-free listening ({seconds}-second silence) — "
              f"speak, and I will send after {seconds} seconds of "
              f"silence and answer out loud. Stop any time with "
              f"Ctrl-C; the microphone closes when the loop stops.")
        headphones = True if a.headphones else False if a.speakers else None

        def _listen_hf(timeout, on_partial=None):
            ok, text, why = voicemod.listen_once(
                timeout, on_partial=on_partial)
            if ok:
                print(f"Heard: {text}")
                _log_chat("owner", text)
            elif why:
                print(why)
            return ok, text, why

        def _reply_hf(text):
            reply = voicemod._brain_reply(text)
            print(reply)
            _log_chat("helper", reply)
            return reply

        loop = voicemod.HandsFreeLoop(
            mode=a.mode, listen_fn=_listen_hf, reply_fn=_reply_hf,
            headphones=headphones, listen_timeout=5.0, log_fn=_log_chat)
        try:
            summary = loop.run(
                max_turns=getattr(a, "turns", None))
        except KeyboardInterrupt:
            loop.stop()
            summary = {"turns": loop.turns, "heard": loop.heard,
                       "spoken": loop.spoken,
                       "stopped_reason": "stopped (Ctrl-C)"}
            _log_chat("helper", summary["stopped_reason"])
        finally:
            try:
                voicemod.set_handsfree(False)
            except OSError:
                pass
        print(f"Hands-free stopped ({summary['stopped_reason']}) — "
              f"{summary['turns']} turn(s). The microphone is closed.")
        return 0
    print("unknown voice operation "
          "(on | off | status | listen | duplex-on | duplex-off | "
          "handsfree | session-on | session-off)")
    return 2


def cmd_notes(a):
    from tools import voice_notes as notesmod
    if a.op == "list":
        print(notesmod.list_notes_from_file())
        return 0
    if a.op == "search":
        if not a.text:
            print("notes search needs words to look for — for "
                  "example: notes search tea")
            return 2
        store = fm.load_memories()
        _heal_legacy(store)
        hits = notesmod.recall_notes_for(store, " ".join(a.text))
        if not hits:
            print("No voice note matches that.")
            return 0
        for hit in hits:
            print(notesmod.format_recall(hit))
        return 0
    # "add" — a write, so master gates it.
    b = blocked()
    if b:
        print(b)
        return 1
    if not a.text:
        print("notes add needs the note itself — for example: "
              "notes add remember this: buy more tea")
        return 2
    result = notesmod.add_note_to_file(" ".join(a.text))
    print(result["reply"])
    return 0 if result["row"] is not None else 1


def cmd_finance(a):
    from tools import finance as financemod
    # Finance is read-only maths over numbers the owner types in:
    # no writes, no accounts, so no blocked() gate.
    if not a.text:
        print(financemod.command_help())
        return 0
    text = " ".join(a.text)
    print(financemod.format_result(
        financemod.parse_finance_command(text)))
    return 0


def cmd_calc(a):
    from tools import calculator as calcmod
    # The calculator is read-only maths over numbers the owner
    # types in: no writes, no accounts, so no blocked() gate.
    if not a.text:
        print(calcmod.command_help())
        return 0
    text = " ".join(a.text)
    print(calcmod.format_result(
        calcmod.parse_calculator_command(text)))
    return 0


def cmd_project(a):
    """project show | set | note | question | list | clear — the
    current-project note (tools/project_note.py). set / note /
    question / clear only write the note file in self/ — no model,
    no network, no other files. Bare `project` shows the note."""
    if a.op is None or a.op == "show":
        text = projectmod.format_for_prompt()
        if text:
            print(text)
        else:
            print("No current project set — project set <slug> <title> "
                  "to start one.")
        return 0
    if a.op == "list":
        current = projectmod.current_slug()
        slugs = projectmod.list_projects()
        for slug in slugs:
            mark = " (current)" if slug == current else ""
            print("%s%s" % (slug, mark))
        if not slugs:
            print("No project folders yet.")
        return 0
    if a.op == "set":
        if not a.text:
            print("project set needs a slug and a title: "
                  "project set <slug> <title> [--about <text>]")
            return 2
        slug = a.text[0]
        title = " ".join(a.text[1:]) or slug
        note = projectmod.set_current(slug, title, about=a.about or "")
        print("Current project: %s (%s)" % (note["title"], note["slug"]))
        return 0
    if a.op == "note":
        if not a.text:
            print("project note needs the decision to remember: "
                  "project note <text>")
            return 2
        try:
            projectmod.add_decision(" ".join(a.text))
        except ValueError as e:
            print(e)
            return 2
        print("Noted.")
        return 0
    if a.op == "question":
        if not a.text:
            print("project question needs the open question: "
                  "project question <text>")
            return 2
        try:
            projectmod.add_question(" ".join(a.text))
        except ValueError as e:
            print(e)
            return 2
        print("Noted.")
        return 0
    if a.op == "clear":
        projectmod.clear_current()
        print("Current project cleared.")
        return 0
    print("unknown project operation "
          "(show | set | note | question | list | clear)")
    return 2


def cmd_curiosity(a):
    if a.op == "next":
        row = curiosity.next_curiosity()
        print(json.dumps(row, indent=2) if row
              else "No open curiosity right now.")
        return 0
    if a.op == "list":
        rows = [r for r in curiosity.load_curiosities()
                if r.get("status") == "open"]
        if not rows:
            print("No open curiosities.")
            return 0
        for r in rows:
            print(f"{r['id']}: {curiosity.curiosity_text(r)} (topic: {r['topic']})")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "answer":
        if a.id is None or not a.text:
            print("curiosity answer needs --id <id> and --text <answer>.")
            return 2
        try:
            row, mem = curiosity.answer_curiosity(a.id, a.text, source="owner")
        except OSError:
            print("I could not save that answer — it is not stored. "
                  "Nothing else was lost.")
            return 1
        if row is None:
            print(f"No curiosity with id {a.id}.")
            return 1
        print(f"Answered: {curiosity.curiosity_text(row)}")
        if mem:
            print(f"Remembered as a fact "
                  f"(confidence {mem['confidence']}).")
        return 0
    if a.op == "brush-off":
        if a.id is None:
            print("curiosity brush-off needs --id <id>.")
            return 2
        try:
            row = curiosity.brush_off(a.id)
        except OSError:
            print("I could not save that brush-off — the curiosity "
                  "is still open. Nothing else was lost.")
            return 1
        print("Dropped — I won't ask that again." if row
              else f"No curiosity with id {a.id}.")
        return 0
    if a.op == "drop":
        if a.id is None:
            print("curiosity drop needs --id <id>.")
            return 2
        try:
            row = curiosity.drop_curiosity(a.id)
        except OSError:
            print("I could not save that drop — the curiosity is "
                  "still open. Nothing else was lost.")
            return 1
        print("Dropped." if row else f"No curiosity with id {a.id}.")
        return 0
    print("unknown curiosity operation "
          "(next | list | answer | brush-off | drop)")
    return 2


def cmd_schematic(a):
    """schematic <description> — real KiCad + SVG + BOM + netlist files
    under projects/<slug>/. --brain lets a loaded brain refine the
    title only; generation never depends on it."""
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("tools"):
        print("Tools switch is OFF.")
        return 1
    r = schemmod.generate_schematic(a.description, name=a.name or None,
                                    use_brain=bool(a.brain))
    if not r["ok"]:
        print(r["error"])
        return 1
    print("Schematic: %s" % r["title"])
    print("  parts: %s" % ", ".join(r["components"]))
    for f in r["files"]:
        print("  wrote %s" % f)
    for note in r["notes"]:
        print("  note: %s" % note)
    if r["brain_used"]:
        print("  (title refined by the loaded brain)")
    else:
        print("  (no brain used — deterministic template output)")
    print("  Open the .kicad_sch in KiCad and run ERC before ordering parts.")
    return 0


def cmd_wiring(a):
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("tools"):
        print("Tools switch is OFF.")
        return 1
    r = schemmod.generate_wiring(a.description, name=a.name or None,
                                 use_brain=bool(a.brain))
    if not r["ok"]:
        print(r["error"])
        return 1
    print("Wiring: %s" % r["title"])
    print("  parts: %s" % ", ".join(r["components"]))
    for f in r["files"]:
        print("  wrote %s" % f)
    for note in r["notes"]:
        print("  note: %s" % note)
    if r["brain_used"]:
        print("  (title refined by the loaded brain)")
    else:
        print("  (no brain used — deterministic template output)")
    print("  Read with the matching _netlist.txt — no PCB layout file "
          "is made here.")
    return 0


def cmd_blueprint(a):
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("tools"):
        print("Tools switch is OFF.")
        return 1
    r = schemmod.generate_blueprint(a.description, name=a.name or None,
                                    use_brain=bool(a.brain))
    print("Blueprint: %s" % r["title"])
    print("  size: %.0f x %.0f x %.0f mm (W x D x H), material: %s"
          % (r["dimensions_mm"][0], r["dimensions_mm"][1],
             r["dimensions_mm"][2], r["material"]))
    for f in r["files"]:
        print("  wrote %s" % f)
    for note in r["notes"]:
        print("  note: %s" % note)
    if r["brain_used"]:
        print("  (title refined by the loaded brain)")
    else:
        print("  (no brain used — deterministic template output)")
    print("  Use the dimensions on the drawing, not the drawing scale.")
    return 0


def cmd_needs(a):
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("tools"):
        print("Tools switch is OFF.")
        return 1
    r = needsmod.generate_needs(a.job, name=a.name or None,
                                use_brain=bool(a.brain))
    print(r["files"][0])
    print("Needs assessment for: %s" % (a.job or "(no job given)"))
    print("  domains: %s" % ", ".join(r["domains"]))
    print("  source: %s" % r["source"])
    print("  time: %s" % r["estimates"]["time"])
    print("  cost: %s" % r["estimates"]["cost"])
    print("  wrote %s" % r["files"][0])
    return 0


def cmd_tasks(a):
    """tasks list|add|run|report — one list per project, in
    projects/<slug>/tasks.md. Gated by master
    like every other command that runs or writes anything."""
    if a.op == "report":
        text, err = tasksmod.read_last_report(
            getattr(a, "project", None) or None)
        print(err if err else text)
        return 0 if text else 1
    if a.op == "drylog":
        # The dry-run log, readable from the CLI: what Wren
        # would have done, and did not. (Stage 3 S3-0.)
        from tools import safety_floor as _sf
        print(_sf.read_dry_run_log())
        return 0
    if a.op == "shadow":
        # Shadow mode (Stage 3 S3-0): Wren runs alongside the
        # owner while she does a task herself, proposing step
        # by step what it would have done, live, and executing
        # NOTHING. The plan is drafted first and shown; each
        # proposal waits for her to do the step herself (Enter
        # to go on, "stop" to end). There is no executor here
        # at all — proposals are words in a log, never actions.
        task_text = " ".join(getattr(a, "text", None) or []).strip()
        if not task_text:
            print("tasks shadow needs the task: tasks shadow "
                  "<what you are doing>")
            return 2
        job, err = stepsmod.draft_plan(task_text)
        if err:
            print(err)
            return 1
        print(stepsmod.format_plan(job))
        from tools import safety_floor as _sf
        session, err = _sf.start_shadow(task_text)
        if err:
            print(err)
            return 1
        print("Shadow mode: I will propose each step as you do "
              "it — I execute nothing. Press Enter after each "
              "step, or type stop to end.")
        for step in job.get("steps") or []:
            if step.get("status") != "open":
                continue
            res = session.propose(step.get("text") or "",
                                  tool=step.get("tool"),
                                  app=step.get("app"))
            print(res["proposal"])
            if res.get("note"):
                print(res["note"])
            try:
                answer = input("Done it yourself? (Enter to go on, "
                               "stop to end) ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "stop"
            if answer in ("stop", "quit", "no"):
                break
        print(session.end())
        return 0
    if a.op == "list":
        project = getattr(a, "project", None)
        if not project:
            from gui import project_store as pstore
            entries = pstore.list_projects(BASE / "projects")
            names = [e["name"] for e in entries
                     if e["kind"] == "project"]
            if not names:
                print("No projects yet.")
                return 0
            for name in names:
                parsed = tasksmod.parse_tasks(
                    tasksmod.tasks_path(name))
                open_n = sum(1 for t in parsed["tasks"]
                             if t["status"] == "open")
                print(f"{name}: {open_n} open, "
                      f"{len(parsed['tasks'])} total")
            return 0
        parsed = tasksmod.parse_tasks(tasksmod.tasks_path(project))
        if not parsed["tasks"]:
            print(f"No tasks on the list for {project} yet.")
            return 0
        for i, t in enumerate(parsed["tasks"]):
            marker = {"open": "[ ]", "done": "[x]",
                      "needs_you": "[!]"}[t["status"]]
            line = f"{i}. {marker} {t['text']}"
            if t.get("note"):
                line += f" ({t['note']})"
            print(line)
        if parsed["malformed"]:
            print(f"{len(parsed['malformed'])} line(s) in the list "
                  f"are not tasks and were left as they were.")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "add":
        if not getattr(a, "project", None) or not getattr(a, "text", None):
            print("tasks add needs a project and the task text: "
                  "tasks add <project> <text>")
            return 2
        ok, msg, _parsed = tasksmod.add_task(
            a.project, " ".join(a.text))
        print(msg)
        return 0 if ok else 1
    if a.op in ("plan", "steps"):
        # Draft a step plan for one task and show it first. "plan"
        # drafts it and saves it; "steps" drafts it and then runs
        # it on its own — the plan is drafted first, then done,
        # with no waiting on the owner to say go (V36: the plan
        # approval step was revoked, Nov 17).
        if not getattr(a, "project", None) or getattr(a, "index", None) is None:
            print("tasks %s needs a project and a task number: "
                  "tasks %s <project> --index <n>" % (a.op, a.op))
            return 2
        parsed = tasksmod.parse_tasks(tasksmod.tasks_path(a.project))
        if a.index < 0 or a.index >= len(parsed["tasks"]):
            print("That task is not on the list any more.")
            return 2
        task = parsed["tasks"][a.index]
        if task["status"] != "open":
            print("That task is %s — only an open task gets a plan."
                  % task["status"])
            return 1
        job, err = stepsmod.draft_plan(task["text"], project=a.project,
                                       task_index=a.index)
        if err:
            print(err)
            return 1
        stepsmod.bind_job_to_task(job, a.project, a.index, task["text"])
        ok, msg = stepsmod.save_job(job)
        if not ok:
            print(msg)
        print(stepsmod.format_plan(job))
        if a.op == "plan":
            print("Plan saved as job %s — run it with: tasks resume %s"
                  % (job["id"], job["id"]))
            return 0
        # "steps" runs the plan on its own: drafting first, then
        # doing — no asking the owner to say go (V36). The
        # approve_plan call below is only the state change from
        # draft to running, not an owner approval.
        job, err = stepsmod.approve_plan(job)
        if err:
            print(err)
            return 1
        if getattr(a, "dry_run", False):
            job["dry_run"] = True
            print("Dry run — nothing in this plan will execute. "
                  "Read it afterwards with: tasks drylog")
        rep = stepsmod.run_job(job, switches=switches())
        print(tasksmod.format_report(rep))
        if rep.get("report_path"):
            print(f"Report written to {rep['report_path']}")
        return 0 if rep.get("ok") else 1
    if a.op == "resume":
        # Carry on a half-finished (or awaiting) job: ask first,
        # unless --go. A job found "running" was cut off by the
        # app closing — it resumes from its saved state.
        job_id = getattr(a, "job", None) or getattr(a, "project", None)
        if not job_id:
            print("tasks resume needs a job id: tasks resume <job-id>")
            return 2
        job, err = stepsmod.load_job(job_id)
        if err:
            print(err)
            return 1
        print(stepsmod.resume_prompt(job))
        print(stepsmod.format_plan(job))
        go = getattr(a, "go", False)
        if not go:
            try:
                answer = input("Carry on? (yes/no) ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "no"
            go = answer in ("y", "yes", "go")
        if not go:
            print("Not carrying on — the job stays saved as %s."
                  % job["id"])
            return 0
        if job.get("status") in ("awaiting_approval", "draft",
                                 "needs_you", "failed"):
            # Carry-on: a job that stopped to ask or failed is
            # approved again here (approve_plan re-opens its
            # waiting/failed steps); a job already approved runs
            # straight on.
            job, err = stepsmod.approve_plan(job)
            if err:
                print(err)
                return 1
        if getattr(a, "dry_run", False):
            job["dry_run"] = True
            print("Dry run — nothing in this plan will execute. "
                  "Read it afterwards with: tasks drylog")
        rep = stepsmod.run_job(job, switches=switches())
        print(tasksmod.format_report(rep))
        if rep.get("report_path"):
            print(f"Report written to {rep['report_path']}")
        return 0 if rep.get("ok") else 1
    if a.op == "run":
        if not getattr(a, "project", None):
            print("tasks run needs a project: tasks run <project>")
            return 2
        if getattr(a, "loop", False):
            interval = getattr(a, "interval_min", None) or \
                tasksmod.DEFAULT_LOOP_INTERVAL_MIN
            print(f"Working the list for {a.project}, one pass every "
                  f"{interval} minute(s) — stop any time with Ctrl-C. "
                  f"The machine must stay on; nothing runs after "
                  f"this stops.")
            try:
                summary = tasksmod.run_loop(
                    a.project, interval_min=interval)
            except KeyboardInterrupt:
                print("Stopped (Ctrl-C) — the microphone was never "
                      "opened and no server is left running.")
                return 0
            print(f"Loop stopped ({summary['stopped_reason']}) — "
                  f"{summary['passes']} pass(es).")
            for rep in summary["reports"]:
                print(tasksmod.format_report(rep))
            return 0
        try:
            rep = tasksmod.run_list(a.project)
        except KeyboardInterrupt:
            print("Stopped (Ctrl-C) — the task in progress was left "
                  "open, nothing is left running.")
            return 0
        print(tasksmod.format_report(rep))
        if rep.get("report_path"):
            print(f"Report written to {rep['report_path']}")
        # Online steps (#31): tasks that say "search for X",
        # "open <link>" or "download <file>" run through the
        # online executors (network + master gated, "Needs you"
        # for login/buy/post/form/CAPTCHA) and their results are
        # printed with the local report.
        try:
            from tools import task_steps as taskstepsmod
            _parsed = tasksmod.parse_tasks(tasksmod.tasks_path(a.project))
            _online = [t["text"] for t in _parsed["tasks"]
                       if t["status"] == "open"
                       and taskstepsmod.classify_step(t["text"]) in (
                           "search", "open", "download", "needs-you")]
            if _online:
                _res = taskstepsmod.run_steps(_online, switches=switches())
                print("Online steps:")
                for _r in _res["results"]:
                    print("  [%s] %s — %s" % (_r["status"], _r["step"], _r["detail"]))
                print("  " + _res["summary"])
        except Exception as e:
            print("I could not run the online steps (%s) — the local run above still stands." % e)
        return 0 if rep.get("ok") else 1
    print("unknown tasks operation (list | add | run | report)")
    return 2


def cmd_tracker(a):
    """tracker add|list|due|overdue|reminders — deadlines in
    projects/<slug>/deadlines.md. Listing is read-only; adding
    and marking done are writes, so they are gated by master
    like every other command that writes."""
    if a.op == "list":
        if getattr(a, "project", None):
            items = trackermod.list_deadlines(a.project)
            if not items:
                print(f"No deadlines yet for {a.project}.")
                return 0
            for d in items:
                marker = "[x]" if d["done"] else "[ ]"
                print(f"{marker} {d['date']}: {d['text']}")
            return 0
        items = trackermod.list_all_deadlines()
        if not items:
            print("No deadlines yet in any project.")
            return 0
        print(trackermod.format_due(items))
        return 0
    if a.op == "due":
        print(trackermod.format_due(
            trackermod.due_today(today=getattr(a, "date", None) or None)))
        return 0
    if a.op == "overdue":
        print(trackermod.format_due(
            trackermod.overdue(today=getattr(a, "date", None) or None)))
        return 0
    if a.op == "reminders":
        res = trackermod.reminders(
            today=getattr(a, "date", None) or None)
        if res["blocked"]:
            print(res["blocked"])
            return 1
        print("\n".join(res["lines"]) if res["lines"]
              else "Nothing is due — no deadlines are coming up.")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "add":
        if not getattr(a, "project", None) or not getattr(a, "date", None) \
                or not getattr(a, "text", None):
            print("tracker add needs a project, a date and the deadline: "
                  "tracker add <project> <YYYY-MM-DD> <text>")
            return 2
        ok, msg, _p = trackermod.add_deadline(
            a.project, a.date, " ".join(a.text))
        print(msg)
        return 0 if ok else 1
    if a.op == "done":
        if not getattr(a, "project", None) \
                or getattr(a, "index", None) is None:
            print("tracker done needs a project and the deadline number: "
                  "tracker done <project> <number>")
            return 2
        ok, msg, _p = trackermod.mark_deadline_done(
            a.project, a.index, "done by hand")
        print(msg)
        return 0 if ok else 1
    print("unknown tracker operation "
          "(list | add | done | due | overdue | reminders)")
    return 2


def cmd_reminders(a):
    """reminders tick — the one-shot CLI shape of the GUI
    60-second tick: fire due reminders and ask the next
    missed check-in, printing both. The question is asked
    once and the pending answer is picked up by the next
    chat turn, CLI or GUI. Never raises."""
    if a.op != "tick":
        print("unknown reminders operation (tick)")
        return 2
    from tools import reminder_tick as remindmod
    try:
        res = trackermod.reminders()
    except Exception:
        print("I could not read the reminders.")
        return 1
    if isinstance(res, dict) and res.get("blocked"):
        print(res["blocked"])
        return 1
    if isinstance(res, dict):
        items = res.get("items") or []
    else:
        items = res or []
    try:
        due = remindmod.due_now(items, base=BASE)
    except Exception:
        due = []
    for item in due:
        print(remindmod.fire_line(item))
    if due:
        try:
            remindmod.mark_fired(due)
        except Exception:
            pass
    try:
        from tools import dialogue_state as _ds
        if _ds.pending() is None:
            missed = remindmod.missed_now(items)
            if missed:
                line = remindmod.checkin_line(missed[0])
                print(line)
                remindmod.mark_asked([missed[0]])
                _ds.set_pending(
                    "missed_checkin", line,
                    remindmod.checkin_canonical(missed[0]))
    except Exception:
        pass
    return 0


def cmd_backup(a):
    """backup now|status|list|restore — dated copies of the
    owner's work under backups/. Listing/status are read-only;
    now/restore write, so they are gated by master (the module
    itself also refuses when blocked)."""
    if a.op == "status":
        print(backupmod.status_text())
        return 0
    if a.op == "list":
        backups = backupmod.list_backups()
        if not backups:
            print("No backups yet — run 'backup now'.")
            return 0
        for b in backups:
            print(f"{b['name']}: {b['files']} file(s), "
                  f"made {b['date']}")
        return 0
    if a.op == "restore":
        if not getattr(a, "name", None):
            print("backup restore needs the backup name: "
                  "backup restore <YYYY-MM-DD-HHMMSS> [--confirm]")
            return 2
        res = backupmod.restore(a.name, confirm=bool(
            getattr(a, "confirm", False)))
        # Backup log (#29): every import and every rejection is recorded.
        try:
            from tools import backup_log as blog
            if res.get("ok"):
                blog.record_import(a.name)
            else:
                blog.record_import_rejected(
                    a.name, res.get("message", "restore failed"))
        except Exception:
            pass
        print(res["message"])
        return 0 if res.get("ok") else 1
    if a.op == "now":
        res = backupmod.backup_now()
        try:
            from tools import backup_log as blog
            if res.get("ok"):
                _latest = backupmod.list_backups()
                blog.record_export(
                    _latest[0]["name"] if _latest else "backup")
        except Exception:
            pass
        print(res["message"])
        return 0 if res.get("ok") else 1
    print("unknown backup operation (now | status | list | restore)")
    return 2


def cmd_manual_backup(a):
    """manual-backup export [path] | restore <path> — the file
    she moves herself. export writes one portable JSON file
    (dated name in the current directory when no path is
    given); restore reads a file she picks and puts it back,
    hash-checked, with the current files kept aside first.
    Both refuse plainly under master OFF."""
    from tools import backup as manualmod
    if a.op == "export":
        res = manualmod.export_backup(getattr(a, "path", None))
        print(res["message"])
        return 0 if res.get("ok") else 1
    if a.op == "restore":
        if not getattr(a, "path", None):
            print("manual-backup restore needs the backup file: "
                  "manual-backup restore <file.json>")
            return 2
        res = manualmod.restore_backup(a.path)
        print(res["message"])
        return 0 if res.get("ok") else 1
    print("unknown manual-backup operation (export | restore)")
    return 2


def cmd_letters(a):
    """letters write | read <file> | status | list — the
    letters to the person Wren is talking with (first
    crossover piece).
    write assembles a dated letter from what Wren is
    carrying and saves it in the outbox folder (with a
    sha256 sidecar); read takes a reply file Bunny hands
    over and learns from it through the three paths only
    (facts with provenance, procedures, claim-ledger
    answers). status and list say what is waiting. Letters
    are manual — the handover is the control — and both
    directions refuse plainly under master OFF. No new switch."""
    from tools import letters as letmod
    if a.op == "write":
        res = letmod.write_letter()
        print(res["message"])
        return 0 if res.get("ok") else 1
    if a.op == "read":
        if not getattr(a, "path", None):
            print("letters read needs the reply file: "
                  "letters read <file.md>")
            return 2
        res = letmod.read_reply(a.path)
        print(res["message"])
        if res.get("parked"):
            print("Parked for Bunny to decide:")
            for line in res["parked"]:
                print("  - %s" % line)
        return 0 if res.get("ok") else 1
    if a.op == "status":
        st = letmod.letter_status()
        print("Letters written: %d sent, %d replies read."
              % (st["letters_sent"], st["replies_read"]))
        if st["last_letter_sent"]:
            print("Last letter sent: %s." % st["last_letter_sent"])
        if st["last_reply_read"]:
            print("Last reply read: %s." % st["last_reply_read"])
        if st["waiting_replies"]:
            print("%d reply(ies) waiting in the inbox."
                  % st["waiting_replies"])
        else:
            print("No replies waiting.")
        if st["pending_questions"]:
            print("Questions waiting for an answer:")
            for q in st["pending_questions"]:
                print("  - %s" % q)
        return 0
    if a.op == "list":
        listed = letmod.list_letters()
        print("Outbox (letters Wren wrote):")
        for row in listed["outbox"]:
            print("  %s — %s" % (row["name"], row["first"]))
        if not listed["outbox"]:
            print("  (none yet)")
        print("Inbox (replies to read):")
        for row in listed["inbox"]:
            print("  %s — %s" % (row["name"], row["first"]))
        if not listed["inbox"]:
            print("  (none yet)")
        return 0
    print("unknown letters operation (write | read | status | list)")
    return 2



def cmd_watch(a):
    """watch list | show | record | replay | delete | status |
    correct.

    list / show / delete / status are read-only except delete.
    record and replay are blocked by master OFF
    (tools/watch_learn.py switches_blocked), like every other
    writing command. There is NO watch_learn switch (Bunny,
    2026-11-09 ~21:20 CST, all builds ~21:30): the owner's
    explicit ask ("watch record <name>") is the gate.
    record runs until Ctrl-C: with pynput installed it watches
    live input; without it, it reads typed steps from the
    terminal, one per line, and an empty line finishes. replay
    runs the saved steps in the open and stops at the first
    needs-you step, failed step, window mismatch, or stop.
    correct (Stage 4 S2) files a one-line rule about HOW a
    procedure is done — shown back next time it runs, and a
    failed run demotes the procedure. A rule is a way of
    doing, never a fact: it lives in
    self/procedure_corrections.json, never in memory."""
    if a.op == "list":
        rows = watchmod.list_procedures()
        if not rows:
            print("No learned procedures yet — ask me to watch you "
                  "do something first (watch record <name>).")
            return 0
        for r in rows:
            needs = (" — %d step(s) need you"
                     % len(r["needs_you_steps"])
                     if r["needs_you_steps"] else "")
            print("- %s (%d steps%s)%s"
                  % (r["name"], r["steps"],
                     (" — %s" % r["goal"]) if r["goal"] else "", needs))
        return 0
    if a.op == "status":
        ok, msg = watchmod.recorder_available()
        print("Watching live input: %s" % msg)
        ok, msg = watchmod.engine_available()
        print("Replaying: %s" % msg)
        print("Screen size: %s"
              % (watchmod.screen_size() or "could not be read here"))
        print("State: %s" % watchmod.state_text())
        return 0
    if a.op == "show":
        if not a.name:
            print("watch show needs a name: watch show <name>")
            return 1
        proc = watchmod.load_procedure(a.name)
        if proc is None:
            print("There is no procedure called %r." % a.name)
            return 1
        print(watchmod.render_procedure(proc))
        return 0
    if a.op == "delete":
        if not a.name:
            print("watch delete needs a name: watch delete <name>")
            return 1
        ok, msg = watchmod.delete_procedure(a.name)
        print(msg)
        return 0 if ok else 1
    if a.op == "correct":
        if not a.name:
            print("watch correct needs a name: "
                  "watch correct <name> <one-line rule>")
            return 1
        if not (a.rule or "").strip():
            print("Give the rule itself — one line, in your words: "
                  "watch correct <name> <rule>")
            return 1
        from tools import corrections as corrmod
        ok, msg = corrmod.add_correction(a.name, a.rule)
        print(msg)
        return 0 if ok else 1
    if a.op == "record":
        if not a.name:
            print("watch record needs a name: "
                  "watch record <name> --goal <what it is for>")
            return 1
        if not a.goal:
            print("Tell me what the task is first — I only watch "
                  "one exact task you name (--goal <what it is for>).")
            return 1
        session, msg = watchmod.begin_watch(
            a.name, a.goal, window_fn=watchmod.foreground_window)
        if session is None:
            print(msg)
            return 1
        print(msg)
        ok, _msg = watchmod._ensure_recorder()
        if ok:
            # Live input: pynput listeners feed the session.
            # Clicks on Wren's own window are skipped — the Stop
            # click must never become a recorded step.
            from pynput import keyboard as _kb
            from pynput import mouse as _ms

            def _window_is_wren():
                return (watchmod.foreground_window()
                        == "Wren")

            def _on_click(x, y, button, pressed):
                if _window_is_wren():
                    return
                session.note_event(
                    {"kind": "click", "x": x, "y": y,
                     "button": str(button).split(".")[-1],
                     "pressed": pressed})

            def _on_press(key):
                if _window_is_wren():
                    return
                try:
                    text = key.char
                except AttributeError:
                    text = None
                session.note_event(
                    {"kind": "key",
                     "key": text if text is not None else str(key),
                     "pressed": True})

            def _on_release(key):
                session.note_event(
                    {"kind": "key", "key": str(key), "pressed": False})

            def _on_scroll(x, y, dx, dy):
                if _window_is_wren():
                    return
                session.note_event(
                    {"kind": "scroll", "dx": dx, "dy": dy})

            ml = _ms.Listener(on_click=_on_click,
                              on_scroll=_on_scroll)
            kl = _kb.Listener(on_press=_on_press,
                              on_release=_on_release)
            ml.start()
            kl.start()
            print("Watching live input — do it once, then press "
                  "Ctrl-C to stop and save.")
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                print("\nStopping — saving what was recorded.")
            finally:
                ml.stop()
                kl.stop()
        else:
            # No live recorder: typed steps, one per line.
            print("pynput is not installed, so I cannot watch live "
                  "input. Type each step in plain words — 'click "
                  "400,300', 'type hello', 'press enter', 'wait 3', "
                  "'open notepad' — one per line, empty line to "
                  "finish.")
            try:
                while True:
                    line = input("> ").strip()
                    if not line:
                        break
                    ok, msg = session.note_step_text(line)
                    print(msg)
            except KeyboardInterrupt:
                print("\nStopping — saving what was recorded.")
        ok, _proc, msg = watchmod.finish_watching(session)
        print(msg)
        return 0 if ok else 1
    if a.op == "replay":
        if not a.name:
            print("watch replay needs a name: watch replay <name>")
            return 1
        print("Replaying %r — say stop any time "
              "(Ctrl-C stops between steps)." % a.name)
        try:
            rep = watchmod.replay_procedure(
                a.name, start_index=max(0, (a.from_step or 1) - 1),
                window_checker=watchmod.foreground_window,
                capture=watchmod.capture_screen_hash
                if a.verify else None,
                verify=bool(a.verify))
        except KeyboardInterrupt:
            watchmod.request_stop()
            print("\nStopped — the rest was not done.")
            return 1
        print(watchmod.format_replay(rep))
        return 0 if rep["ok"] else 1
    print("unknown watch operation "
          "(list | show | record | replay | delete | status | correct)")
    return 2


def cmd_teach(a):
    """teach list | show | start | step | done | correct |
    confirm | practice | prove | stuck | resume | abandon |
    status | delete.

    Guided lessons (Bunny, Nov 13 ~16:56 CST): show it, Wren
    repeats it back, Wren practices while you watch, Wren
    proves it with one clean run before the lesson is saved.
    Gated by the teach_me switch being OFF or master OFF:
    start (including the live finish), step,
    done, correct, confirm, practice, prove, stuck, resume,
    abandon. Not gated: read-only list, status, show — and
    delete, which removes a saved lesson at the owner's
    explicit request. start --live records live input like
    watch record does (pynput when installed, typed steps when
    not); without --live, steps come from `teach step <name>
    <step>`. practice and prove replay the steps in the open;
    prove saves the lesson as a procedure only on one clean
    run.
    """
    from tools import teach_me as teachmod
    s = switches()
    if a.op == "list":
        rows = teachmod.list_lessons()
        if not rows:
            print("No lessons yet — start one with "
                  "'teach start <name> --goal <what it is for>'.")
            return 0
        for row in rows:
            print(teachmod._status_line(row))
        return 0
    if a.op == "status":
        lesson = teachmod._current_lesson()
        if lesson is None:
            print("No lesson is open right now.")
            return 0
        print(teachmod._status_line(lesson))
        return 0
    if a.op == "show":
        if not a.name:
            print("teach show needs a name: teach show <name>")
            return 1
        lesson = teachmod.load_lesson(a.name)
        if lesson is None:
            print("There is no lesson called %r." % a.name)
            return 1
        print(teachmod._status_line(lesson))
        if lesson.get("state") == teachmod.STATE_REPEAT_BACK:
            print(teachmod.repeat_back_text(lesson))
        return 0
    if a.op == "delete":
        if not a.name:
            print("teach delete needs a name: teach delete <name>")
            return 1
        ok, msg = teachmod.delete_lesson(a.name)
        print(msg)
        return 0 if ok else 1
    if a.op == "start":
        if not a.name:
            print("teach start needs a name: "
                  "teach start <name> --goal <what it is for>")
            return 1
        goal = a.goal or a.name
        teacher = a.teacher
        lesson, msg = teachmod.start_lesson(
            a.name, goal, teacher=teacher,
            teacher_named_by_owner=bool(teacher), switches=s)
        if lesson is None:
            print(msg)
            return 1
        print(msg)
        if not a.live:
            return 0
        # Live showing: record input like watch record does.
        session, wmsg = watchmod.begin_watch(
            a.name, goal, window_fn=watchmod.foreground_window)
        if session is None:
            print(wmsg)
            return 1
        print(wmsg)
        ok, _msg = watchmod._ensure_recorder()
        if ok:
            from pynput import keyboard as _kb
            from pynput import mouse as _ms

            def _window_is_wren():
                return (watchmod.foreground_window() == "Wren")

            def _on_click(x, y, button, pressed):
                if _window_is_wren():
                    return
                session.note_event(
                    {"kind": "click", "x": x, "y": y,
                     "button": str(button).split(".")[-1],
                     "pressed": pressed})

            def _on_press(key):
                if _window_is_wren():
                    return
                try:
                    text = key.char
                except AttributeError:
                    text = None
                session.note_event(
                    {"kind": "key",
                     "key": text if text is not None else str(key),
                     "pressed": True})

            def _on_release(key):
                session.note_event(
                    {"kind": "key", "key": str(key), "pressed": False})

            def _on_scroll(x, y, dx, dy):
                if _window_is_wren():
                    return
                session.note_event(
                    {"kind": "scroll", "dx": dx, "dy": dy})

            ml = _ms.Listener(on_click=_on_click,
                              on_scroll=_on_scroll)
            kl = _kb.Listener(on_press=_on_press,
                              on_release=_on_release)
            ml.start()
            kl.start()
            print("Showing live — do it once, then press "
                  "Ctrl-C to stop recording.")
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                print("\nStopping — saving what was recorded.")
            finally:
                ml.stop()
                kl.stop()
        else:
            print("pynput is not installed, so I cannot watch live "
                  "input. Type each step in plain words — 'click "
                  "400,300', 'type hello', 'press enter', 'wait 3', "
                  "'open notepad' — one per line, empty line to "
                  "finish.")
            try:
                while True:
                    line = input("> ").strip()
                    if not line:
                        break
                    ok, msg = session.note_step_text(line)
                    print(msg)
            except KeyboardInterrupt:
                print("\nStopping — saving what was recorded.")
        ok, msg = teachmod.finish_live_showing(a.name, session,
                                               switches=s)
        print(msg)
        return 0 if ok else 1
    if a.op in ("step", "done", "correct", "confirm", "practice",
               "prove", "stuck", "resume", "abandon"):
        lesson = teachmod._current_lesson()
        if a.name:
            lesson = teachmod.load_lesson(a.name)
        if lesson is None:
            print("No lesson is open right now — start one with "
                  "'teach start <name> --goal <what it is for>'.")
            return 1
        name = lesson.get("name")
        speaker = a.as_name or "owner"
        if a.op == "step":
            if not (a.text or "").strip():
                print("teach step needs the step itself: "
                      "teach step <name> <step>")
                return 1
            ok, msg = teachmod.add_step(name, a.text,
                                        speaker=speaker, switches=s)
            print(msg)
            return 0 if ok else 1
        if a.op == "done":
            text, msg = teachmod.finish_showing(name, speaker=speaker,
                                                switches=s)
            print(text if text else msg)
            return 0 if text else 1
        if a.op == "correct":
            if not (a.text or "").strip():
                print("teach correct needs the correction: "
                      "teach correct <name> <one-line rule>")
                return 1
            ok, msg = teachmod.apply_correction(name, a.text,
                                                speaker=speaker,
                                                switches=s)
            print(msg)
            return 0 if ok else 1
        if a.op == "confirm":
            ok, msg = teachmod.confirm_repeat_back(name,
                                                   speaker=speaker,
                                                   switches=s)
            print(msg)
            return 0 if ok else 1
        if a.op == "practice":
            _rep, msg = teachmod.practice(
                name, switches=s,
                window_checker=watchmod.foreground_window,
                capture=watchmod.capture_screen_hash
                if a.verify else None,
                verify=bool(a.verify))
            print(msg)
            return 0
        if a.op == "prove":
            _rep, msg = teachmod.prove(
                name, switches=s,
                window_checker=watchmod.foreground_window,
                capture=watchmod.capture_screen_hash
                if a.verify else None,
                verify=bool(a.verify))
            print(msg)
            return 0
        if a.op == "stuck":
            ok, msg = teachmod.mark_stuck(
                name, a.text or "I do not know how", speaker=speaker,
                switches=s)
            print(msg)
            return 0 if ok else 1
        if a.op == "resume":
            ok, msg = teachmod.resume_from_stuck(name,
                                                 speaker=speaker,
                                                 switches=s)
            print(msg)
            return 0 if ok else 1
        if a.op == "abandon":
            ok, msg = teachmod.abandon(name, speaker=speaker,
                                       switches=s)
            print(msg)
            return 0 if ok else 1
    print("unknown teach operation (list | show | start | step | "
          "done | correct | confirm | practice | prove | stuck | "
          "resume | abandon | status | delete)")
    return 2


def cmd_routines(a):
    """routines list | show <name> | start <name> | runs |
    run <id> | step <run-id> <n> <done|skipped|open> — the
    routine packs (Stage 4 S2, tools/routines.py). A pack is
    a named checklist the owner can edit, started with one
    tap, never auto-added. Starting a pack opens a dated run
    — it does not run anything by itself."""
    from tools import routines as routmod
    routmod.ensure_default_packs()
    if a.op == "list":
        rows = routmod.list_packs()
        if not rows:
            print("No routine packs yet.")
            return 0
        for r in rows:
            print("- %s (%d steps)%s" % (
                r["name"], r["steps"],
                (" — %s" % r["description"]) if r["description"] else ""))
        return 0
    if a.op == "show":
        if not a.name:
            print("routines show needs a name: routines show <name>")
            return 1
        pack = routmod.load_pack(a.name)
        if pack is None:
            print("There is no routine pack called %r." % a.name)
            return 1
        print(routmod.render_pack(pack))
        return 0
    if a.op == "start":
        if not a.name:
            print("routines start needs a name: routines start <name>")
            return 1
        ok, run = routmod.start_pack(a.name)
        if not ok:
            print(run)
            return 1
        print(routmod.render_run(run))
        return 0
    if a.op == "runs":
        rows = routmod.list_runs()
        if not rows:
            print("No routine runs yet.")
            return 0
        for r in rows:
            print("- %s (%s) — %d of %d steps done"
                  % (r["id"], r["name"], r["done"], r["total"]))
        return 0
    if a.op == "run":
        if not a.name:
            print("routines run needs an id: routines run <run-id>")
            return 1
        run = routmod.load_run(a.name)
        if run is None:
            print("There is no run called %r." % a.name)
            return 1
        print(routmod.render_run(run))
        return 0
    if a.op == "step":
        parts = list(a.text or [])
        if not a.name or len(parts) < 2:
            print("routines step needs a run, a step, and a state: "
                  "routines step <run-id> <n> <done|skipped|open>")
            return 1
        try:
            index = int(parts[0]) - 1
        except ValueError:
            print("The step has to be a number: routines step <run-id> "
                  "<n> <done|skipped|open>")
            return 1
        ok, msg = routmod.mark_step(a.name, index, parts[1],
                                    " ".join(parts[2:]))
        print(msg)
        return 0 if ok else 1
    print("unknown routines operation "
          "(list | show | start | runs | run | step)")
    return 2


def cmd_ledger(a):
    """ledger list [YYYY-MM] | month [YYYY-MM] | export
    [YYYY-MM] | verify | add-income <amount> <description> |
    add-expense <amount> <description> | reverse <id>
    <reason> | year [YYYY] | thin [YYYY] | receipt <id>
    <path> — the money books (Stage 4 S2, tools/ledger.py).
    Decimal throughout, reversals never deletion, no delete
    function anywhere. `year` is the Schedule C year summary,
    `thin` lists the thin records, `receipt` attaches a
    receipt file to an expense row (Stage 5 S3)."""
    from tools import ledger as ledgermod
    if a.op == "list":
        year, month = _ledger_month(a)
        rows = ledgermod.list_entries(year=year, month=month)
        if not rows:
            print("No ledger entries%s."
                  % (" for %04d-%02d" % (year, month)
                     if year else " yet."))
            return 0
        for e in rows:
            print("#%d  %s  %-11s  %12s  %s" % (
                e["id"], e["date"], e["kind"], e["amount"],
                e["description"]))
        return 0
    if a.op == "month":
        year, month = _ledger_month(a)
        summary = ledgermod.month_summary(year, month)
        print(ledgermod.format_month_summary(summary))
        return 0 if summary.get("ok") else 1
    if a.op == "export":
        year, month = _ledger_month(a)
        text = ledgermod.export_text(year, month)
        path = Path("self") / "desk" / (
            "statement-%04d-%02d.txt" % (year, month))
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as e:
            print("The statement could not be written (%s)." % e)
            return 1
        print(text)
        print("\nSaved to %s." % path)
        return 0
    if a.op == "verify":
        problems = ledgermod.verify()
        if not problems:
            print("The books are clean — every entry reads, every "
                  "receipt and credit note has its ledger entry.")
            return 0
        for problem in problems:
            print("- %s" % problem)
        return 1
    if a.op == "year":
        parts = list(a.text or [])
        try:
            year = int(parts[0]) if parts else \
                __import__("datetime").date.today().year
        except ValueError:
            print("The year has to be a number: ledger year [YYYY]")
            return 1
        summary = ledgermod.year_summary(year)
        print(ledgermod.format_year_summary(summary))
        return 0 if summary.get("ok") else 1
    if a.op == "thin":
        parts = list(a.text or [])
        year = None
        if parts:
            try:
                year = int(parts[0])
            except ValueError:
                print("The year has to be a number: ledger thin "
                      "[YYYY]")
                return 1
        thin = ledgermod.thin_records(year=year)
        if not thin:
            print("No thin records%s — every entry has an amount, "
                  "a date, a counterparty, and (for expenses) a "
                  "receipt." % (" in %d" % year if year else ""))
            return 0
        for row in thin:
            print("#%d  %s  %-11s  %12s  %s — %s"
                  % (row["id"], row["date"] or "", row["kind"],
                     row["amount"] or "", row["description"] or "",
                     "; ".join(row["flags"])))
        return 0
    if a.op == "receipt":
        parts = list(a.text or [])
        if len(parts) < 2:
            print("ledger receipt needs an entry and a file: "
                  "ledger receipt <id> <path>")
            return 1
        ok, entry = ledgermod.attach_receipt(parts[0], parts[1])
        if not ok:
            print(entry)
            return 1
        print("Receipt attached to entry #%d: %s."
              % (entry["id"], entry["receipt"]))
        return 0
    if a.op in ("add-income", "add-expense"):
        parts = list(a.text or [])
        if len(parts) < 2:
            print("ledger %s needs an amount and a description: "
                  "ledger %s <amount> <description>"
                  % (a.op, a.op))
            return 1
        fn = (ledgermod.add_income if a.op == "add-income"
              else ledgermod.add_expense)
        ok, entry = fn(parts[0], " ".join(parts[1:]))
        if not ok:
            print(entry)
            return 1
        print("Entry #%d filed: %s %s — %s."
              % (entry["id"], entry["kind"], entry["amount"],
                 entry["description"]))
        return 0
    if a.op == "reverse":
        parts = list(a.text or [])
        if len(parts) < 2:
            print("ledger reverse needs an entry and a reason: "
                  "ledger reverse <id> <reason>")
            return 1
        try:
            entry_id = int(parts[0])
        except ValueError:
            print("The entry has to be a number: "
                  "ledger reverse <id> <reason>")
            return 1
        ok, entry = ledgermod.reverse_entry(
            entry_id, " ".join(parts[1:]))
        if not ok:
            print(entry)
            return 1
        print("Entry #%d reversed by entry #%d — the original stays."
              % (entry_id, entry["id"]))
        return 0
    print("unknown ledger operation (list | month | export | verify | "
          "add-income | add-expense | reverse | year | thin | "
          "receipt)")
    return 2


def _ledger_month(a):
    """(year, month) from a YYYY-MM argument, or this month
    when none is given. (None, None) when it does not parse."""
    parts = list(a.text or [])
    if not parts:
        import datetime
        today = datetime.date.today()
        return today.year, today.month
    try:
        year, month = parts[0].split("-", 1)
        year, month = int(year), int(month)
        if not 1 <= month <= 12:
            raise ValueError
        return year, month
    except (ValueError, TypeError):
        return None, None


def cmd_desk(a):
    """desk export <kind> <number> <pdf|docx|xlsx> |
    tax-area <area> — the business desk's own commands
    (Stage 4 S2). The desk itself has no switch and no
    send path; these are read-only except the export, which
    writes one file beside the plain-text copy. `tax-area`
    is a one-shot lookup, not a setting (Bunny, Nov 12
    ~15:31 — ask-or-lookup, always): give the parish or
    city and it looks the current rate up for there, right
    now, and stores nothing about the area."""
    if a.op == "export":
        parts = list(a.text or [])
        if len(parts) < 3:
            print("desk export needs a kind, a number, and a format: "
                  "desk export <kind> <number> <pdf|docx|xlsx>")
            return 1
        from tools import desk_export as exportmod
        ok, path = exportmod.export_record(parts[0], parts[1], parts[2])
        print(path)
        return 0 if ok else 1
    if a.op == "tax-area":
        area = " ".join(list(a.text or [])).strip()
        from tools import desk as deskmod
        if not area:
            print("Which parish or city is this for? Give the area "
                  "— desk tax-area <area> — and the current rate "
                  "gets looked up for there. Nothing about the "
                  "area is stored; ask again next time.")
            return 0
        out = deskmod.lookup_tax_rate(area=area)
        if out.get("fresh"):
            print("Tax rate for %s: %s%% — fresh lookup from %s, %s."
                  % (area,
                     (out["rate"] * 100).normalize(),
                     out["source"], out["date"]))
        else:
            print(out.get("note") or "Using the stored rate.")
            print("Stored rate: %s%%." % (out["rate"] * 100).normalize())
        return 0
    print("unknown desk operation (export | tax-area)")
    return 2


def cmd_doc_graph(a):
    """doc-graph about <name> | entities | check — the
    document graph (Stage 4 S3, tools/doc_graph.py). The
    about leg needs the knowledge_graph switch ON; entities
    and check only read the graph file."""
    from tools import doc_graph as dgmod
    if a.op == "about":
        name = " ".join(list(a.text or [])).strip()
        if not name:
            print("doc-graph about needs a name: "
                  "doc-graph about <name>")
            return 1
        if not dgmod.knowledge_graph_enabled():
            print("The document graph is OFF — turn on the "
                  "knowledge_graph switch first (Switches tab). "
                  "Nothing has been extracted while it is off.")
            return 1
        result = dgmod.answer_about(None, name)
        print(result["answer"])
        print("\n(%s)" % result["status"])
        return 0
    if a.op == "entities":
        status = dgmod.graph_status()
        print(status["status"])
        graph = dgmod.load_graph()
        for node in sorted(graph.get("entities", {}).values(),
                           key=lambda n: (n["kind"], n["label"])):
            print("- %s (%s)" % (node["label"], node["kind"]))
        return 0
    if a.op == "check":
        graph = dgmod.load_graph()
        catches = graph.get("catches", [])
        if not catches:
            print("No conflicts caught — nothing in the graph "
                  "disagrees with anything else.")
            return 0
        for catch in catches:
            print("- %s" % catch["note"])
            print("  %s said %s; %s said %s."
                  % (Path(catch["old_file"]).name,
                     catch["old_value"],
                     Path(catch["new_file"]).name,
                     catch["new_value"]))
        return 0
    print("unknown doc-graph operation (about | entities | check)")
    return 2


def cmd_seeing(a):
    """seeing test | status | sample — the seeing loop
    (Stage 4 S4, tools/seeing_loop.py). `test` runs the
    scripted sights through the loop and says what speaks
    and why the rest stay silent — no camera needed.
    `status` is the loop plus the resident-RAM measurement.
    `sample` is the sampling decision: what is due, together
    or separately."""
    from tools import seeing_loop as seemod
    if a.op == "status":
        loop = seemod.SeeingLoop(switches=switches())
        print(loop.status()["status"])
        ram = loop.measure_resident_ram()
        print("Resident RAM: this process %d MB, %d llama-server(s) "
              "totalling %d MB."
              % (ram["own_rss_bytes"] // (1024 * 1024),
                 len(ram["llama_servers"]),
                 sum(s["rss_bytes"] for s in ram["llama_servers"])
                 // (1024 * 1024)))
        print(ram["note"])
        return 0
    if a.op == "sample":
        loop = seemod.SeeingLoop(switches=switches())
        result = loop.sample_due(switches=switches())
        print(result["reason"])
        print("Free RAM: %d MB (together needs %d MB free)."
              % (result["free_ram_bytes"] // (1024 * 1024),
                 result["ram_floor_bytes"] // (1024 * 1024)))
        return 0
    if a.op == "test":
        loop = seemod.SeeingLoop(switches=switches())
        now = time.time()
        sights = [
            ("A cat walked across the desk.", {}),
            ("The screen changed.", {"changed": False}),
            ("nothing", {}),
            ("A dog slept on the rug.", {}),
            ("A bird landed on the sill.", {"brushed_off": True}),
        ]
        # The dog was already talked about — the same scene,
        # so its content matches the last spoken sight and it
        # stays silent. The cat is fresh. Each sight is judged
        # once, in order.
        board_state = {"last_spoken_sight_text":
                       "A dog slept on the rug."}
        speaking, silent = loop.judge(
            [dict({"text": text, "topic": " ".join(
                text.lower().split()[:4]), "changed": True,
                "at": now}, **extra)
             for text, extra in sights],
            board_state=board_state, switches=switches(),
            now=now, hour=12)
        if speaking is not None:
            print("SPEAKS: %s" % speaking["text"])
        else:
            print("Nothing speaks.")
        for entry in silent:
            print("SILENT: %r — %s" % (
                entry["observation"]["text"], entry["reason"]))
        # A snooze and busy each silence the
        # same fresh sight, with their own reason. There are
        # no quiet hours any more (Bunny, Nov 13 ~23:11).
        fresh = {"text": "A cat walked across the desk.",
                 "topic": "a cat walked across",
                 "changed": True, "at": now}
        for label, kwargs in (
                ("staying quiet for a while", {"snoozed": True}),
                ("busy", {"busy": True})):

            _, silent2 = loop.judge(
                [dict(fresh)], board_state={}, now=now, **kwargs)
            print("SILENT (%s): %r — %s" % (
                label, fresh["text"],
                silent2[0]["reason"] if silent2 else "spoke"))
        return 0
    print("unknown seeing operation (test | status | sample)")
    return 2


def cmd_discord_voice(a):
    """discord-voice status | receive-test | listen-test —
    Discord voice (Stage 4 S5, tools/discord_voice.py).
    Voice only; no token, no server, no real channel here.
    `receive-test` runs the scripted receive against the
    fake transport and reports the live test as
    device-gated. `listen-test` runs a scripted listen
    session: two users heard, a channel drop survived, and
    speaking pauses inbound."""
    from tools import discord_voice as voicemod
    if a.op == "status":
        status = voicemod.voice_stack_status()
        print(status["reason"])
        print("discord.py: %s, DAVE (davey): %s, voice-recv: %s, "
              "sherpa-onnx: %s, Vosk: %s."
              % ("yes" if status["discord"] else "no",
                 "yes" if status["davey"] else "no",
                 "yes" if status["voice_recv"] else "no",
                 "yes" if status["sherpa"] else "no",
                 "yes" if status["vosk"] else "no"))
        print("The discord_voice switch is not added until its "
              "channel's first proof exists — there is no proof "
              "yet, so there is no switch to flip.")
        return 0
    if a.op == "receive-test":
        from tools import discord_voice_receive_test as rtest
        import subprocess
        result = subprocess.run(
            [sys.executable, "-m",
             "tools.discord_voice_receive_test", "--fake"],
            capture_output=True, text=True, cwd=BASE)
        print(result.stdout.strip())
        print()
        live = rtest.run_receive_test()
        print("Live test: %s" % live["verdict"].upper())
        print(live["reason"])
        return 0 if result.returncode == 0 else 1
    if a.op == "listen-test":
        frames = [
            {"user": "Bunny", "ssrc": 11, "pcm": b"\x01\x02",
             "speaking": True},
            {"user": "Violet", "ssrc": 22, "pcm": b"\x03\x04",
             "speaking": True},
        ]
        heard = []

        def _stt(frame):
            return {"Bunny": "hello from Bunny",
                    "Violet": "hello from Violet"}.get(
                        frame.get("user"), "")

        transport = voicemod.FakeVoiceTransport(frames)
        bridge = voicemod.VoiceBridge(
            transport, allowlist={"voice_channel": "test-voice"},
            switches=switches(),
            on_transcript=lambda u, t: heard.append((u, t)),
            stt_fn=_stt)
        ok, reason = bridge.start()
        print(reason)
        if not ok:
            return 1
        for _ in range(3):
            tick = bridge.listen_tick()
            print(tick["reason"])
        print("Heard: %s" % (heard or "nobody"))
        transport.drop()
        tick = bridge.listen_tick()
        print("After the drop: %s (bridge alive: %s)"
              % (tick["reason"], tick["alive"]))
        print("Bridge status: %s" % bridge.status()["status"])
        bridge.stop()
        return 0
    print("unknown discord-voice operation "
          "(status | receive-test | listen-test)")
    return 2


def cmd_calendar(a):
    """calendar status | sync | list | add <title> <YYYY-MM-DD>
    <HH:MM> | contacts | config — the calendar (Stage 4 S6,
    tools/calendar.py). The local .ics half works with no
    switch; sync and the server need the radicale switch ON.
    `config` prints the Radicale config for her PC and saves
    it beside the calendar."""
    from tools import calendar as calmod
    store = calmod.CalendarStore(
        switches=switches())
    if a.op == "status":
        status = store.status()
        print(status["status"])
        print(store.stale_line())
        print(calmod.radicale_setup_notes())
        return 0
    if a.op == "sync":
        report = store.sync()
        print(report["status"])
        return 0
    if a.op == "list":
        events = store.list_events()
        if not events:
            print("No events in the local calendar.")
            print(store.stale_line())
            return 0
        for event in events:
            print("- %s — %s" % (
                event.get("summary") or "(no title)",
                event.get("start") or ""))
        print(store.stale_line())
        return 0
    if a.op == "add":
        parts = list(a.text or [])
        if len(parts) < 3:
            print("calendar add needs a title, a date, and a time: "
                  "calendar add <title> <YYYY-MM-DD> <HH:MM>")
            return 1
        start = "%sT%s:00" % (parts[-2], parts[-1])
        title = " ".join(parts[:-2])
        ok, event = store.add_event(title, start)
        if not ok:
            print(event)
            return 1
        print("Added: %s — %s." % (
            event.get("summary"), event.get("start")))
        if event.get("note"):
            print(event["note"])
        return 0
    if a.op == "contacts":
        contacts = store.list_contacts()
        if not contacts:
            print("No contacts in the local store.")
            return 0
        for contact in contacts:
            print("- %s%s%s" % (
                contact.get("fn") or "(no name)",
                (" — %s" % contact["tel"]) if contact.get("tel")
                else "",
                (" — %s" % contact["email"])
                if contact.get("email") else ""))
        return 0
    if a.op == "config":
        parts = list(a.text or [])
        if not parts:
            print("calendar config needs her PC's tailnet address: "
                  "calendar config <tailnet-ip>")
            print(calmod.radicale_setup_notes())
            return 1
        from tools import calendar as _cal
        text = _cal.generate_radicale_config(
            parts[0], "radicale-data")
        if not text:
            print("That address could not be used for a config.")
            return 1
        path = Path("self") / "calendar" / "radicale.conf"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as e:
            print("The config could not be saved (%s)." % e)
            return 1
        print(text)
        print("Saved to %s — copy it to her PC with the "
              "Radicale install." % path)
        print(calmod.radicale_setup_notes())
        return 0
    print("unknown calendar operation "
          "(status | sync | list | add | contacts | config)")
    return 2


def cmd_skills(a):
    """skills list | show <slug> | run <slug> [args] |
    call <pc-address> <slug> [args] | usage | prune | retire
    — the skill format (Stage 4 S7, tools/skills_format.py).
    A skill is a SKILL.md folder; loading is data-only,
    running is explicit. `run` runs a skill on this PC (a
    script runs here, never on the phone). `call` runs it on
    the PC over the tailnet, from the phone — and needs sync
    ON. `usage` shows which skills have been used, `prune`
    is a dry run of retiring the never-used ones, `retire`
    actually retires them — moved to self/skills_retired/,
    never deleted (Stage 5 S3 tending; no cap)."""
    from tools import skills_format as sfmod
    if a.op == "list":
        result = sfmod.list_skills()
        if not result["loaded"] and not result["refused"]:
            print("No skills yet — skills live in self/skills/, "
                  "one folder per skill, each with a SKILL.md.")
            return 0
        for skill in result["loaded"]:
            blocked = " (blocked: %s)" % skill["blocked_reason"] \
                if skill.get("blocked") else ""
            print("- %s (%s) — %s%s" % (
                skill["slug"], skill["kind"],
                skill["description"] or skill["name"], blocked))
        for refused in result["refused"]:
            print("- %s (refused: %s)" % (
                refused["slug"], refused["reason"]))
        return 0
    if a.op == "show":
        name = " ".join(list(a.text or [])).strip()
        if not name:
            print("skills show needs a name: skills show <slug>")
            return 1
        result = sfmod.load_skill(name)
        if not result.get("ok"):
            print(result["reason"])
            return 1
        skill = result["skill"]
        print("%s (%s, version %s)" % (
            skill["name"], skill["kind"], skill["version"]))
        if skill["description"]:
            print(skill["description"])
        if skill["calls"]:
            print("Calls: %s" % ", ".join(skill["calls"]))
        if skill.get("blocked"):
            print("Blocked: %s" % skill["blocked_reason"])
        print()
        print(skill["body"] or "(no instructions written yet)")
        return 0
    if a.op == "run":
        parts = list(a.text or [])
        if not parts:
            print("skills run needs a name: skills run <slug> "
                  "[args]")
            return 1
        result = sfmod.load_skill(parts[0])
        if not result.get("ok"):
            print(result["reason"])
            return 1
        from tools import calculator as calcmod
        capabilities = {
            "calculator": lambda text: (
                calcmod.try_answer(text) or
                "I did not recognise that sum."),
        }
        out = sfmod.run_skill(
            result["skill"], args=parts[1:],
            capabilities=capabilities)
        if not out.get("ok"):
            print(out["reason"])
            return 1
        print(out["result"])
        return 0
    if a.op == "call":
        parts = list(a.text or [])
        if len(parts) < 2:
            print("skills call needs an address and a name: "
                  "skills call <pc-address> <slug> [args]")
            return 1
        out = sfmod.call_pc_skill(
            parts[0], parts[1], args=parts[2:],
            switches=switches())
        if not out.get("ok"):
            print(out["reason"])
            return 1
        print(out["result"])
        return 0
    if a.op == "usage":
        from tools import skills_tending as tendmod
        print(tendmod.tending_summary())
        return 0
    if a.op == "prune":
        from tools import skills_tending as tendmod
        print(tendmod.retire_unused(dry_run=True)["message"])
        print("Nothing was retired. To retire them, run "
              "`skills retire`.")
        return 0
    if a.op == "retire":
        from tools import skills_tending as tendmod
        print(tendmod.retire_unused(dry_run=False)["message"])
        return 0
    print("unknown skills operation "
          "(list | show | run | call | usage | prune | retire)")
    return 2


def cmd_daemon(a):
    """daemon start | stop | status | revoke | unrevoke |
    earned — the Tier C daemon (Stage 4 S8, tools/daemon.py).
    Starts with the program when the switches allow it
    (background_jobs + unattended ON); refuses plainly when
    any gate fails. `revoke` is the deliberate revocation:
    it stops a running daemon, and the daemon will not start
    again until `unrevoke`. `earned` is the device-gated
    record — the month cannot be proven here."""
    from tools import daemon as daemonmod
    if a.op == "status":
        daemon = daemonmod.Daemon(switches=switches())
        print(daemon.status()["status"])
        return 0
    if a.op == "earned":
        earned = daemonmod.earned_status()
        print(earned["reason"])
        print("Candidate: %s, clean runs: %d, registered: %s, "
              "revoked: %s."
              % (earned["candidate"] or "(none)",
                 earned["clean_runs"],
                 earned["registered"] or "(never)",
                 earned["revoked"]))
        return 0
    if a.op == "start":
        daemon = daemonmod.Daemon(switches=switches())
        ok, reason = daemon.start()
        print(reason)
        if not ok:
            return 1
        print("The daemon is running in this process — stopping "
              "this command stops it. (The service install that "
              "survives the window closing is the installer's "
              "offer, on her PC.)")
        try:
            while daemon.running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        daemon.stop()
        print(daemon.status()["status"])
        return 0
    if a.op == "stop":
        print("No daemon is running in this process — the daemon "
              "runs inside the app or inside `daemon start`. "
              "Stop it there, or stop the service on her PC.")
        return 0
    if a.op == "revoke":
        daemon = daemonmod.Daemon(switches=switches())
        ok, reason = daemon.revoke(
            "Deliberate revocation from the command line.")
        print(reason)
        return 0 if ok else 1
    if a.op == "unrevoke":
        daemon = daemonmod.Daemon(switches=switches())
        ok, reason = daemon.unrevoke()
        print(reason)
        return 0 if ok else 1
    print("unknown daemon operation "
          "(start | stop | status | revoke | unrevoke | earned)")
    return 2


def cmd_trust(a):
    """trust status [job-type] | levels | revoke <job-type>
    [reason...] | unrevoke <job-type> | month-done <job-type>
    [note...] — the earning record (Stage 5 S2,
    tools/earning.py). A record, never a gate: a level says
    where a job type stands and grants nothing. `month-done`
    is the owner's word that the month is done — only she
    closes it, never the code."""
    from tools import earning as earnmod
    from tools import permissions as permmod
    op = a.op or "levels"
    if op == "levels":
        print(earnmod.levels_text())
        return 0
    if op == "status":
        job_type = (a.name or "").strip()
        if not job_type:
            print(earnmod.levels_text())
            return 0
        status = permmod.trust_status(job_type)
        rev = permmod.revocation_status(job_type)
        print("%s: level %s — %d run(s), %d clean in a row, "
              "graduated: %s."
              % (job_type, earnmod.level_name(status["level"]),
                 status["runs"], status["clean_runs"],
                 status["graduated"]))
        if rev["revoked"]:
            print("REVOKED at %s: %s"
                  % (rev["revoked_at"] or "?", rev["revoked_reason"]))
        return 0
    if op in ("revoke", "unrevoke"):
        job_type = (a.name or "").strip()
        if not job_type:
            print("Give the job type: trust %s <job-type>" % op)
            return 2
        if op == "revoke":
            reason = " ".join(a.text or []).strip()
            r = permmod.revoke_graduation(job_type, reason=reason)
        else:
            r = permmod.unrevoke_graduation(job_type)
        if not r.get("ok"):
            print(r.get("error") or "That could not be done.")
            return 1
        print("Graduation %s for %s."
              % ("revoked" if op == "revoke" else "restored", job_type))
        return 0
    if op == "month-done":
        job_type = (a.name or "").strip()
        if not job_type:
            print("Give the job type: trust month-done <job-type> "
                  "[note...]")
            return 2
        note = " ".join(a.text or []).strip()
        r = earnmod.record_month_done(job_type, note)
        if not r.get("ok"):
            print(r.get("reason") or "That could not be recorded.")
            return 1
        print("Month recorded done for %s — now level %s."
              % (job_type, earnmod.level_name(r["level"])))
        return 0
    print("unknown trust operation "
          "(status | levels | revoke | unrevoke | month-done)")
    return 2


def cmd_agenda(a):
    """agenda list | add <words> | propose | accept <id> |
    done <id> | graduate <id> <job-type> — Wren's own list
    of things to do (Stage 5 S0, tools/agenda.py).

    Propose-only: the list is what graduation graduates
    FROM. `propose` runs the self-review tick — one item
    per open loop (open research questions, due follow-ups,
    queued long-run tasks) — and never runs, accepts, or
    graduates anything. `graduate` is the owner move that
    turns an item into the named job type, and S2's earning
    record counts it from there. Master OFF
    proposes nothing."""
    from tools import agenda as agmod

    op = a.op or "list"
    if op == "list":
        print(agmod.list_text())
        return 0
    if op == "add":
        text = " ".join([a.name] + list(a.text or [])).strip()
        if not text or text == "None":
            print("Give the words for the item: agenda add <words>")
            return 2
        r = agmod.add_item(text, "owner (CLI)")
        if not r.get("ok"):
            print(r.get("reason") or "That item could not be added.")
            return 1
        print("Added to the agenda as #%d (proposed): %s"
              % (r["item"]["id"], r["item"]["text"]))
        return 0
    if op == "propose":
        b = blocked()
        if b:
            print(b)
            return 1
        r = agmod.propose_from_open_loops(switches=switches())
        for item in r.get("proposed") or []:
            print("Proposed #%d: %s (from: %s)"
                  % (item["id"], item["text"], item["source"]))
        print(r.get("reason") or "")
        return 0
    if op in ("accept", "done", "graduate"):
        try:
            item_id = int(a.name)
        except (TypeError, ValueError):
            print("Give the item number: agenda %s <id>" % op)
            return 2
        if op == "accept":
            r = agmod.accept_item(item_id)
        elif op == "done":
            r = agmod.done_item(item_id)
        else:
            job_type = " ".join(a.text or []).strip()
            r = agmod.graduate_item(item_id, job_type)
        if not r.get("ok"):
            print(r.get("reason") or "That item could not be moved.")
            return 1
        item = r["item"]
        print("Agenda #%d is now %s: %s"
              % (item["id"], item["status"], item["text"]))
        return 0
    print("unknown agenda operation "
          "(list | add | propose | accept | done | graduate)")
    return 2


def cmd_research_loop(a):
    """research-loop list | add <question> | tick | claims |
    questions | resolve <claim-id> <removed|qualified|
    unresolved> — the self-directed research loop, attended
    form (Stage 3 S3-3, tools/research_loop.py).

    `tick` researches exactly ONE open question from the
    "still don't know" list (oldest unanswered, or the one
    blocking the most work), from trusted sources only, and
    stores each finding in the claim ledger with source +
    date + confidence. A new source is proposed on the
    review list, never added silently. NOTHING from the loop
    is ever written to memory — findings live in the ledger,
    gaps live in the queue with a retry date. Files may be
    read (Ask my files) when they may hold helpful info;
    nothing from files is proposed to memory. Guarded: a
    failure is one plain line, never a traceback."""
    from tools import research_loop as loop

    b = blocked()
    if b:
        print(b)
        return 1
    op = a.op or "list"
    if op == "list":
        open_qs = loop.list_open_questions()
        claims = loop.list_claims()
        if not open_qs and not claims:
            print("The research queue is empty and the claim "
                  "ledger is empty — add a question with: "
                  "research-loop add <question>")
            return 0
        if open_qs:
            print("Still don't know:")
            for q in open_qs:
                print("  #%d %s (added %s; last try %s; retry %s; "
                      "blocking %s)"
                      % (q.get("id"), q.get("question"),
                         q.get("added_date"),
                         q.get("last_attempt_date") or "never",
                         q.get("retry_date") or "any time",
                         q.get("blocking") or 0))
        if claims:
            print("Claim ledger:")
            print(loop.format_ledger(claims))
        return 0
    if op == "questions":
        open_qs = loop.list_open_questions()
        if not open_qs:
            print("No open research questions.")
            return 0
        for q in open_qs:
            print("#%d %s" % (q.get("id"), q.get("question")))
        return 0
    if op == "claims":
        print(loop.format_ledger())
        return 0
    if op == "add":
        question = " ".join(a.text or []).strip()
        if not question:
            print("Give the question to add: research-loop add "
                  "<question>")
            return 2
        row = loop.add_question(question, blocking=a.blocking)
        if row is None:
            print("That question could not be added.")
            return 1
        print("Added to the research queue: #%d %s"
              % (row.get("id"), row.get("question")))
        return 0
    if op == "tick":
        gate = None
        try:
            from tools import research as researchmod
            gate = researchmod.network_gate()
        except Exception:
            gate = None
        if gate:
            print(gate)
            return 1
        if not switches().get("web", True):
            print("The web switch is OFF — the research loop "
                  "needs the web switch on.")
            return 1
        result = loop.tick(file_search_fn=loop._default_file_search)
        print(result["message"])
        if result.get("proposed_sources"):
            print("Proposed for your yes (on the review list, "
                  "not trusted yet): %s"
                  % ", ".join(result["proposed_sources"]))
        return 0 if result.get("ok") or \
            result.get("status") == "nothing_due" else 1
    if op == "resolve":
        parts = list(a.text or [])
        if len(parts) < 2:
            print("Give the claim id and what happens to it: "
                  "research-loop resolve <id> "
                  "<removed|qualified|unresolved>")
            return 2
        try:
            claim_id = int(parts[0])
        except ValueError:
            print("%r is not a claim id." % parts[0])
            return 2
        action = parts[1].strip().lower()
        row = loop.resolve_unverifiable(claim_id, action)
        if row is None:
            print("No claim #%d, or %r is not one of "
                  "removed / qualified / unresolved."
                  % (claim_id, action))
            return 1
        print("Claim #%d is now %s — it will never be presented "
              "as fact." % (claim_id, row.get("status")))
        return 0
    print("unknown research-loop operation: %s" % op)
    return 2


def cmd_research(a):
    """research search <query> | research fetch <url> |
    research learn <query> | research sources — online research
    (tools/research.py, tools/learn.py).

    Gated like every other tool (master on)
    and by the network switch on top: the network gate names
    the switch when it is off. Searching sends the query words
    to the search engine — that is said in the module, and the
    refusal gate runs before anything is sent.

    learn: look something up ONLINE to learn it (Bunny,
    2026-11-09 ~21:30/21:37 CST) — the first result from a
    source the owner has APPROVED is stored as a learned memory
    row with its source and date. An unapproved source is never
    learned from, however good the result looks."""

    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "sources":
        rows = learnmod.trusted_sources()
        if not rows:
            print("No trusted sources yet. The catalog starts with "
                  "proposed sources (DuckDuckGo Lite, Wikipedia, "
                  "arXiv, PubMed) — approve one with: sources "
                  "approve <name>")
            print("See all proposed sources with: sources list")
            return 0
        for r in rows:
            print("%s — %s (covers: %s; approved %s)"
                  % (r.get("name"), r.get("url"), r.get("covers"),
                     (r.get("say_so") or {}).get("date", "?")))
        return 0
    gate = researchmod.network_gate()
    if gate:
        print(gate)
        return 1
    # The web switch (V15, #32): research is gated on network
    # AND web — network is the real gate, web lets the owner
    # turn web access off while keeping local network tools.
    if not switches().get("web", True):
        print("The web switch is OFF — research needs the web switch on.")
        return 1
    if a.op == "search":
        query = " ".join(a.text or [])
        r = researchmod.search(query)
        print(researchmod.format_search(r))
        return 0 if r.get("ok") else 1
    if a.op == "fetch":
        url = " ".join(a.text or [])
        r = researchmod.fetch(url)
        print(researchmod.format_fetch(r))
        return 0 if r.get("ok") else 1
    if a.op == "learn":
        query = " ".join(a.text or [])
        r = learnmod.learn_from_research(query)
        print(r["message"])
        return 0 if r.get("ok") else 1
    print("unknown research operation (search | fetch | learn | sources)")
    return 2


def cmd_sources(a):
    """sources propose <name> --url <url> --covers <covers> |
    sources approve <name> | sources reject <name> | sources
    list — the online-source catalog (tools/learn.py).

    Proposing never trusts: a source becomes trusted only when
    the owner approves that exact source (say-so recorded in
    the row). Gated like every other writing command."""
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "list":
        rows = learnmod.list_sources()
        if not rows:
            print("No sources in the catalog.")
            return 0
        for r in rows:
            print("%s — %s (covers: %s; %s, added %s)"
                  % (r.get("name"), r.get("url"), r.get("covers"),
                     r.get("status"), r.get("added_date")))
        return 0
    if a.op == "propose":
        if not a.name or not a.url or not a.covers:
            print("sources propose needs a name, --url <address> "
                  "and --covers <what it covers>.")
            return 2
        try:
            r = learnmod.propose_source(a.name, a.url, a.covers,
                                        today=_today())
        except OSError:
            print("I could not save that proposal — nothing was "
                  "stored. Nothing else was lost.")
            return 1
        print(r.get("message"))
        return 0 if r.get("ok") else 1
    if a.op == "approve":
        if not a.name:
            print("sources approve needs a name.")
            return 2
        say_so = {"by": "owner", "date": _today(), "source": a.name}
        try:
            r = learnmod.approve_source(a.name, say_so=say_so,
                                        today=_today())
        except OSError:
            print("I could not save that approval — nothing was "
                  "approved. Nothing else was lost.")
            return 1
        print(r.get("message"))
        return 0 if r.get("ok") else 1
    if a.op == "reject":
        if not a.name:
            print("sources reject needs a name.")
            return 2
        try:
            r = learnmod.reject_source(a.name)
        except OSError:
            print("I could not save that removal — the source is "
                  "still in the catalog. Nothing else was lost.")
            return 1
        print(r.get("message"))
        return 0 if r.get("ok") else 1
    print("unknown sources operation "
          "(propose | approve | reject | list)")
    return 2


def cmd_learn(a):
    b = blocked()
    if b:
        print(b)
        return 1
    say_so = None
    if a.say_so:
        say_so = {"by": "owner", "date": _today(), "tool": a.say_so}
    try:
        r = learnmod.learn(a.topic, say_so=say_so)
    except OSError:
        print("I could not save what I learned — nothing was stored. "
              "Nothing else was lost.")
        return 1
    print(r.get("message") or json.dumps(r, indent=2))
    return 0 if r.get("ok") else 1


def cmd_soak(a):
    if a.op == "status":
        st = soakmod.status()
        print(f"Soak-and-digest: {'ON' if st['enabled'] else 'OFF'}")
        print(soakmod.SOAK_EXPLANATION)
        print(f"buffer: {st['entries']}/{st['max_items']} items, "
              f"{st['chars']}/{st['max_chars']} characters"
              + (f" — FULL ({st['full_reason']})" if st["full"] else ""))
        if st["watched"]:
            for path in st["watched"]:
                print(f"  watching: {path}")
        else:
            print("  watching no files (soak watch <path> to add one).")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "on":
        soakmod.set_soak(True)
        print("Soak-and-digest is ON.")
        print(soakmod.SOAK_EXPLANATION)
        return 0
    if a.op == "off":
        soakmod.set_soak(False)
        print("Soak-and-digest is OFF — the buffer waits as it is; "
              "nothing is digested until you turn it back on or run "
              "soak digest --force.")
        return 0
    if a.op == "watch":
        if not a.path:
            print("soak watch needs --path <file to watch>.")
            return 2
        state = soakmod.load_state()
        ok, msg = soakmod.watch_file(state, a.path)
        if ok:
            if not _try_save(lambda: soakmod.save_state(state),
                             "the soak state"):
                print("I could not save the soak state, so that file "
                      "is not being watched after all.")
                return 1
        print(msg)
        return 0 if ok else 1
    if a.op == "unwatch":
        if not a.path:
            print("soak unwatch needs --path <file to stop watching>.")
            return 2
        state = soakmod.load_state()
        removed = soakmod.unwatch_file(state, a.path)
        if removed:
            if not _try_save(lambda: soakmod.save_state(state),
                             "the soak state"):
                print("I could not save the soak state, so that file "
                      "may still be watched.")
                return 1
            print(f"No longer watching {a.path}.")
        else:
            print(f"Was not watching {a.path}.")
        return 0 if removed else 1
    if a.op == "digest":
        try:
            rep = soakmod.digest(force=bool(getattr(a, "force", False)))
        except Exception as e:
            print(f"I could not run the digest ({e}) — the buffer is "
                  f"unchanged, nothing was lost. Try again, or run "
                  f"soak status to see what is in the buffer.")
            return 1
        if not rep.get("ok"):
            print(rep.get("message", "Digest refused."))
            return 1
        if rep.get("deferred"):
            print(rep.get("message", "The thought is still going — "
                                     "nothing digested yet."))
            print(f"  buffer remaining: {rep['buffer_remaining']} "
                  f"({rep.get('carried', 0)} carried over unfinished)")
            return 0
        print(f"Digest for {rep['date']}:")
        print(f"  entries seen: {rep['entries_seen']} "
              f"(turns {rep['turns_seen']}, files {rep['files_seen']}), "
              f"buffer remaining: {rep['buffer_remaining']}")
        print(f"  turns: {rep['turns_relearned']} relearned, "
              f"{rep['turns_repeated']} repeated-topic, "
              f"{rep['turns_skipped_already_stored']} already stored live")
        print(f"  watched files: {rep['files_stored']} stored"
              + (f", unreadable: {', '.join(rep['files_unreadable'])}"
                 if rep["files_unreadable"] else ""))
        print(f"  contradictions: {rep['contradictions_found']}, "
              f"curiosities noticed: {rep['curiosities_noticed']}, "
              f"summary row: {rep['summary_row_id']}")
        if rep.get("carried"):
            print(f"  carried over unfinished: {rep['carried']} item(s) "
                  f"of a thought still going, kept raw in the buffer")
        if rep.get("nothing_important"):
            print("  nothing was important enough to keep — the rest "
                  "was let go with no summary row")
        for note in rep.get("contradiction_notes", []):
            print(f"  contradiction: {note}")
        v = rep["verify"]
        print(f"  memories: live {v['live']}, superseded {v['superseded']}, "
              f"hidden {v['hidden']}, total {v['total']} — "
              f"conservation {'holds' if v['holds'] else 'BROKEN'}")
        print(f"  digest file: {rep['digest_file']}")
        return 0
    print("unknown soak operation "
          "(status | on | off | watch | unwatch | digest)")
    return 2


def cmd_sysaudio(a):
    """System sound: on / off / status / listen / watch.

    status is read-only. on, off, listen and watch are blocked
    by a master OFF, like every other writing command. on refuses
    plainly when the listener could not run (wrong platform,
    missing library or model, no output device) and the switch
    stays OFF — an ON switch behind a listener that never starts
    would be a lie. listen hears one phrase; watch keeps
    listening until stopped (Ctrl-C) or the switch goes off.
    Heard speech is printed and saved as a heard note, never as
    if the owner said it."""
    if a.op == "status":
        s = switches()
        print(f"System sound: {'ON' if s.get('system_audio') else 'OFF'}")
        print(sysaudio_mod.SYSTEM_AUDIO_EXPLANATION)
        reason = sysaudio_mod.system_audio_status(s)
        if reason:
            print(reason)
        else:
            print("Ready — the loopback tap can open.")
        try:
            state = soakmod.load_state()
            heard = [e for e in state.get("entries", [])
                     if e.get("type") == "heard"]
            if heard:
                print(f"  {len(heard)} heard note(s) waiting in the soak "
                      f"buffer for the next digest.")
        except Exception:
            pass
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "on":
        s = switches()
        reason = sysaudio_mod.system_audio_ready(s)
        if reason:
            print(reason)
            print("System sound stays OFF.")
            return 1
        sysaudio_mod.set_system_audio(True)
        name = sysaudio_mod.loopback_device_name()
        print("System sound is ON — listening to the PC's sound%s."
              % (f" ({name})" if name else ""))
        print(sysaudio_mod.SYSTEM_AUDIO_EXPLANATION)
        return 0
    if a.op == "off":
        sysaudio_mod.set_system_audio(False)
        print("System sound is OFF — nothing is being heard from the "
              "PC's sound.")
        return 0
    if a.op in ("listen", "watch"):
        reason = sysaudio_mod.system_audio_status(switches())
        if reason:
            print(reason)
            return 1
        if a.op == "listen":
            ok, text, lreason = sysaudio_mod.listen_system_once(
                timeout=a.seconds)
            if ok and text:
                sysaudio_mod.handle_heard(text)
            elif lreason:
                print(lreason)
                return 1
            else:
                print("Nothing was playing, or nothing was said — "
                      "silence, not an error.")
            return 0
        listener = sysaudio_mod.SystemAudioListener(
            on_heard=sysaudio_mod.handle_heard, on_status=print)
        ok, wreason = listener.start()
        if not ok:
            print(wreason)
            return 1
        try:
            while listener.running:
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("Stopping system-sound listening.")
        finally:
            listener.stop()
        return 0
    print("unknown sysaudio operation "
          "(status | on | off | listen | watch)")
    return 2


def cmd_net(a):
    """Network commands (tools/network.py). `net status` only reports
    which system tools exist, like check-tools, so it is ungated.
    Everything else needs master on, the tools
    switch and the network switch — and live capture needs its own
    explicit --confirm on top (see tools/network.py)."""
    if a.op == "status":
        print("Network tools on this machine, right now:")
        for k, v in netmod.tool_presence().items():
            print(f"  {k}: {'present' if v else 'NOT INSTALLED HERE'}")
        print("Packet reading here is stdlib pcap parsing — no "
              "capture library is needed to read a file. Live "
              "capture needs tcpdump and the raw-socket privilege.")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("tools"):
        print("Tools switch is OFF.")
        return 1
    if not switches().get("network"):
        print("Network switch is OFF — turn it on in "
              "self/switches.json to run network tools.")
        return 1
    if a.op == "diagnose":
        rep = netmod.diagnose(a.target or "127.0.0.1")
        text = netmod.format_diagnose(rep)
        print(text, end="")
        if a.save:
            r = netmod.save_report(a.save, text)
            if r.get("ok"):
                print(f"report saved: {r['path']}")
            else:
                print(f"I could not save that report ({r['error']})")
                return 1
        return 0 if rep.get("ok") else 1
    if a.op == "scan":
        rep = netmod.wifi_scan()
        if rep.get("ok"):
            print(f"WiFi scan via {rep['tool']} on {rep['interface']}:")
            for n in rep["networks"]:
                print(f"  {n.get('ssid') or '(hidden)'} — "
                      f"signal {n.get('signal_dbm') or n.get('signal_percent') or '?'}"
                      f", security {n.get('security') or '?'}")
            if not rep["networks"]:
                print("  no networks found")
        else:
            print(rep.get("reason") or rep.get("error", "?"))
        return 0 if rep.get("ok") else 1
    if a.op == "pcap":
        if not a.file:
            print("net pcap needs --file <path to a .pcap file>.")
            return 2
        rep = netmod.analyse_pcap(a.file)
        text = netmod.format_pcap(rep)
        print(text, end="")
        if a.save:
            r = netmod.save_report(a.save, text)
            if r.get("ok"):
                print(f"report saved: {r['path']}")
            else:
                print(f"I could not save that report ({r['error']})")
                return 1
        return 0 if rep.get("ok") else 1
    if a.op == "subnet":
        if not a.cidr:
            print("net subnet needs --cidr <network, e.g. 192.168.1.0/24>.")
            return 2
        print(netmod.format_subnet(
            netmod.subnet_calc(a.cidr, a.netmask)), end="")
        return 0
    if a.op == "explain":
        if not a.protocol:
            print("net explain needs --protocol <name> "
                  f"(known: {', '.join(netmod.list_protocols())}).")
            return 2
        r = netmod.explain_protocol(a.protocol)
        if r.get("ok"):
            print(r["text"])
            return 0
        print(f"{r['error']} — known protocols: "
              f"{', '.join(r['known'])}")
        return 1
    if a.op == "capture":
        if not a.interface:
            print("net capture needs --interface <local interface>.")
            return 2
        rep = netmod.live_capture(a.interface, count=a.count,
                                  confirm=bool(a.confirm))
        if rep.get("refused"):
            print(rep["reason"])
            return 1
        if not rep.get("ok"):
            print(rep.get("error", "capture failed"))
            return 1
        print(f"captured to {rep['file']}")
        print(netmod.format_pcap(rep["analysis"]), end="")
        return 0
    print("unknown net operation "
          "(status | diagnose | scan | pcap | subnet | explain | capture)")
    return 2


def cmd_scan(a):
    """Pen-testing from the CLI (tools/pentest.py). `scan machine`
    checks this machine; `scan <target>` runs a read-only nmap
    port scan on an allowlisted target; `--profile` picks quick
    (top 100 ports), full (top 1000), service (versions on the
    open ports), or vuln (vulnerability-detection scripts).
    The deep profile needs --confirm — ask-first, every time.
    --allow records the target on the allow-list first (naming
    it on the command line is the owner's authorisation, dated
    and logged). --model lets the security model drive the test
    instead of a single profile. --install downloads nmap first
    when it is missing (this flag is the yes; in chat the same
    download is ask-first). Gates: master OFF
    refuse, the security switch OFF refuses, a target outside
    ALLOWED_TARGETS.txt refuses. No exploits, no password
    cracking, no scanning strangers — ever. Every scan is logged
    to runs/security.log."""
    from tools import pentest as penmod
    b = blocked()
    if b:
        print(b)
        return 1
    if not switches().get("security", True):
        print("Security switch is OFF — turn it on to run a scan.")
        return 1
    target = (a.target or "127.0.0.1").strip()
    if target in ("machine", "my machine", "this machine"):
        if getattr(a, "install", False):
            dl = penmod.download_tool(
                "nmap", confirm=True, switches=switches())
            if dl.get("already"):
                print("nmap is already installed.")
            elif not dl.get("ok"):
                print(dl.get("reason") or dl.get("error"))
                return 1
            else:
                print("nmap is installed now.")
        rep = penmod.check_machine(switches=switches())
        text = penmod.format_check_machine(rep)
        print(text, end="")
        if a.save:
            r = netmod.save_report(a.save, text)
            if r.get("ok"):
                print(f"report saved: {r['path']}")
            else:
                print(f"I could not save that report ({r['error']})")
                return 1
        return 0 if rep.get("ok") else 1
    if getattr(a, "allow", False):
        rec = penmod.record_target(target, switches=switches())
        if not rec.get("ok"):
            print(rec["reason"])
            return 1
        if rec.get("added"):
            print("Recorded %s as a target you named (%s)."
                  % (target, rec.get("day", "?")))
    if getattr(a, "install", False):
        import shutil as _shutil
        if _shutil.which("nmap") is None:
            dl = penmod.download_tool(
                "nmap", confirm=True, switches=switches())
            if dl.get("already"):
                print("nmap is already installed.")
            elif not dl.get("ok"):
                print(dl.get("reason") or dl.get("error"))
                return 1
            else:
                print("nmap is installed now.")
    profile = a.profile
    if profile == "deep":
        profile = "vuln"
    if getattr(a, "model", False):
        rep = penmod.run_model_test(
            target, confirm=bool(a.confirm), switches=switches())
        text = penmod.format_model_test(rep)
        print(text, end="")
        if rep.get("refused"):
            return 1
        if not rep.get("ok"):
            return 1
        if a.save:
            r = netmod.save_report(a.save, text)
            if r.get("ok"):
                print(f"report saved: {r['path']}")
            else:
                print(f"I could not save that report ({r['error']})")
                return 1
        return 0
    rep = penmod.run_scan(target, profile, confirm=bool(a.confirm),
                          switches=switches())
    text = penmod.format_scan(rep)
    print(text, end="")
    if rep.get("refused"):
        return 1
    if not rep.get("ok"):
        return 1
    if a.save:
        r = netmod.save_report(a.save, text)
        if r.get("ok"):
            print(f"report saved: {r['path']}")
        else:
            print(f"I could not save that report ({r['error']})")
            return 1
    return 0


def cmd_review(a):
    b = blocked()
    if b:
        print(b)
        return 1
    try:
        rep = dayreview.review_day(day=a.date)
    except Exception as e:
        print(f"I could not run the end-of-day review ({e}) — "
              f"nothing was lost, and the chat log is still there "
              f"to review from. Try again later.")
        return 1
    print(f"End-of-day review for {rep['date']}:")
    print(f"  turns seen: {rep['turns_seen']} "
          f"(owner {rep['owner_turns_seen']}), "
          f"processed now: {rep['turns_processed']}, "
          f"already handled: {rep['turns_skipped_already_processed']}")
    print(f"  stored: {rep['stored']}, "
          f"corrections: {rep['corrections_applied']}, "
          f"contradictions: {rep['contradictions_found']}, "
          f"curiosities noticed: {rep['curiosities_noticed']}")
    for note in rep["contradiction_notes"]:
        print(f"  contradiction: {note}")
    for reply in rep["correction_replies"]:
        print(f"  correction: {reply}")
    for note in rep["notes"]:
        print(f"  NOTE: {note}")
    v = rep["verify"]
    print(f"  memories: live {v['live']}, superseded {v['superseded']}, "
          f"hidden {v['hidden']}, total {v['total']} — "
          f"conservation {'holds' if v['holds'] else 'BROKEN'}")
    print(f"  review file: {rep['review_file']}")
    return 0


def _sdr_refused(a):
    """Boundary refusal on the owner's stated --purpose, if given."""
    purpose = getattr(a, "purpose", None)
    if purpose:
        r = sdrmod.refuse_check(purpose)
        if r:
            print(r)
            return True
    return False


def _sdr_default_out(a, stem, suffix):
    """Default output path under projects/ for SDR artefacts."""
    out = getattr(a, "out", None)
    if out:
        return out
    return str(BASE / "projects" / (stem + suffix))


def cmd_sdr(a):
    if a.op == "hardware":
        print(sdrmod.hardware_report())
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if _sdr_refused(a):
        return 1
    if a.op == "info":
        if not a.file:
            print("sdr info needs --file <capture file>.")
            return 2
        rep = sigmod.read_iq(a.file, fmt=a.format,
                             sample_rate=a.sample_rate)
        if not rep["ok"]:
            print(rep["error"])
            return 1
        print(f"file: {a.file}")
        print(f"format: {rep['format']} ({'IQ' if rep['is_iq'] else 'real audio, not IQ'})")
        print(f"samples: {rep['count']}")
        print(f"sample rate: {rep['sample_rate']:.0f} Hz")
        print(f"duration: {rep['duration_s']:.3f} s")
        print(f"engine: {rep['engine']}")
        return 0
    if a.op in ("spectrum", "peaks"):
        if not a.file:
            print(f"sdr {a.op} needs --file <capture file> "
                  f"and --sample-rate <Hz> (raw IQ carries no rate).")
            return 2
        rep = sigmod.analyze_file(a.file, fmt=a.format,
                                  sample_rate=a.sample_rate,
                                  fft_size=a.fft_size, top_n=a.top)
        if not rep["ok"]:
            print(rep["error"])
            return 1
        spec = rep["spectrum"]
        print(f"file: {a.file}")
        print(f"format: {rep['format']}, samples: {rep['count']}, "
              f"sample rate: {rep['sample_rate']:.0f} Hz, "
              f"duration: {rep['duration_s']:.3f} s")
        print(f"engine: {spec['method']}, FFT size: {spec['fft_size']}")
        print(f"peak: {spec['peak_freq_hz']:.1f} Hz "
              f"({spec['peak_db']:.1f} dB)")
        snr = rep["snr"]
        if snr.get("ok"):
            print(f"SNR: {snr['snr_db']:.1f} dB "
                  f"(peak {snr['peak_db']:.1f} dB vs noise floor "
                  f"{snr['noise_floor_db']:.1f} dB)")
        else:
            print(f"SNR: could not be measured ({snr.get('error')})")
        obw = rep["occupied_bandwidth"]
        if obw.get("ok"):
            print(f"occupied bandwidth (99% of power): "
                  f"{obw['bandwidth_hz']:.1f} Hz "
                  f"({obw['low_hz']:.1f} – {obw['high_hz']:.1f} Hz)")
        else:
            print(f"occupied bandwidth: could not be measured "
                  f"({obw.get('error')})")
        print("peaks (strongest first):")
        for i, p in enumerate(rep["peaks"], 1):
            print(f"  {i}. {p['freq_hz']:.1f} Hz ({p['db']:.1f} dB)")
        if a.op == "spectrum" and getattr(a, "plot", None) is not None:
            stem = Path(a.file).stem
            plot_path = a.plot if a.plot != "auto" else _sdr_default_out(
                a, "spectrum-" + stem, ".svg")
            Path(plot_path).parent.mkdir(parents=True, exist_ok=True)
            r = sigmod.spectrum_svg(spec, rep["peaks"],
                                    "Spectrum — %s" % Path(a.file).name,
                                    plot_path)
            if r["ok"]:
                print(f"plot: {r['file']} ({r['points_plotted']} points, "
                      f"{r['peaks_marked']} peaks marked)")
            else:
                print(r["error"])
                return 1
        return 0
    if a.op == "demod":
        if not a.file:
            print("sdr demod needs --file <capture file>, --sample-rate "
                  "<Hz> and --mode am|fm.")
            return 2
        if a.mode not in ("am", "fm"):
            print("demod mode must be am or fm — only those two are "
                  "implemented, honestly.")
            return 2
        rep = sigmod.read_iq(a.file, fmt=a.format,
                             sample_rate=a.sample_rate)
        if not rep["ok"]:
            print(rep["error"])
            return 1
        if not rep["is_iq"]:
            print("demod needs IQ, not a WAV file — a WAV file is "
                  "already audio, there is nothing to demodulate.")
            return 1
        fn = sigmod.demod_am if a.mode == "am" else sigmod.demod_fm
        r = fn(list(rep["samples"]), rep["sample_rate"])
        if not r["ok"]:
            print(r["error"])
            return 1
        print(f"demodulated ({a.mode}): {len(r['audio'])} samples at "
              f"{r['sample_rate']:.0f} Hz (audio rate = IQ rate, "
              f"no resampling claimed)")
        print(f"mean level: {r['mean']:.4f}, peak: {r['peak']:.4f}")
        if getattr(a, "out", None):
            wav_path = a.out
            Path(wav_path).parent.mkdir(parents=True, exist_ok=True)
            w = sigmod.write_wav(wav_path, r["audio"],
                                 r["sample_rate"])
            if w["ok"]:
                print(f"wrote {w['file']} ({w['samples']} samples)")
            else:
                print(w["error"])
                return 1
        return 0
    if a.op == "grc":
        if not a.file:
            print("sdr grc needs --file <capture file> and "
                  "--sample-rate <Hz>.")
            return 2
        stem = Path(a.file).stem
        out = a.out or _sdr_default_out(a, stem, ".grc")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        r = sdrmod.grc_flowgraph(a.file, a.sample_rate, out,
                                 title=getattr(a, "title", None)
                                 or "Wren capture viewer")
        if not r["ok"]:
            print(r["error"])
            return 1
        print(f"wrote {r['file']}")
        print(r["note"])
        return 0
    if a.op == "synth":
        if a.freq is None:
            print("sdr synth needs --freq <tone Hz>.")
            return 2
        out = a.out or _sdr_default_out(
            a, "tone-%dHz" % int(a.freq), ".iq")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        r = sigmod.synth_tone(out, a.freq, sample_rate=a.sample_rate,
                              duration_s=a.duration,
                              amplitude=a.amplitude, noise=a.noise,
                              seed=a.seed, fmt=a.format or "complex64",
                              mod=a.mod, mod_freq_hz=a.mod_freq,
                              mod_depth=a.mod_depth)
        if not r["ok"]:
            print(r["error"])
            return 1
        print(f"wrote {r['file']} — synthetic {r['mod']} tone at "
              f"{r['freq_hz']:.0f} Hz, {r['samples']} samples at "
              f"{r['sample_rate']:.0f} Hz ({r['duration_s']:.2f} s)")
        return 0
    print("unknown sdr operation "
          "(info | spectrum | peaks | demod | hardware | grc | synth)")
    return 2


def cmd_signal(a):
    if a.op == "hardware":
        print(sdrmod.hardware_report())
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if _sdr_refused(a):
        return 1
    if a.op in ("spectrum", "peaks"):
        fake = argparse.Namespace(op=a.op, file=a.file, format=a.format,
                                  sample_rate=a.sample_rate,
                                  fft_size=a.fft_size, top=a.top,
                                  plot=getattr(a, "plot", None),
                                  purpose=getattr(a, "purpose", None),
                                  out=None)
        return cmd_sdr(fake)
    if a.op == "demod":
        fake = argparse.Namespace(op="demod", file=a.file,
                                  format=a.format,
                                  sample_rate=a.sample_rate, mode=a.mode,
                                  out=getattr(a, "out", None),
                                  purpose=getattr(a, "purpose", None))
        return cmd_sdr(fake)
    print("unknown signal operation "
          "(spectrum | peaks | demod | hardware)")
    return 2


def main():
    p = argparse.ArgumentParser(prog="helper")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("check-tools")
    sub.add_parser("deps")
    t = sub.add_parser("tool")
    t.add_argument("domain", choices=["physics", "chemistry", "engineering", "security"])
    t.add_argument("op", nargs="?")
    t.add_argument("--speed", type=float, default=20.0)
    t.add_argument("--angle", type=float, default=45.0)
    t.add_argument("--height", type=float, default=0.0)
    t.add_argument("--length", type=float, default=1.0)
    t.add_argument("--mass", type=float, default=1.0)
    t.add_argument("--moles", type=float, default=1.0)
    t.add_argument("--volume", type=float, default=0.0224)
    t.add_argument("--temp", type=float, default=273.15)
    t.add_argument("--formula", default="H2O")
    t.add_argument("--symbol", default="H")
    t.add_argument("--h", type=float, default=1e-7)
    t.add_argument("--voltage", type=float, default=None)
    t.add_argument("--current", type=float, default=None)
    t.add_argument("--resistance", type=float, default=None)
    t.add_argument("--driver", type=int, default=12)
    t.add_argument("--driven", type=int, default=36)
    t.add_argument("--name", default="box")
    t.add_argument("--x", type=float, default=20.0)
    t.add_argument("--y", type=float, default=20.0)
    t.add_argument("--z", type=float, default=10.0)
    t.add_argument("--target", default="127.0.0.1")
    m = sub.add_parser("memory")
    m.add_argument("op", nargs="?", default="list",
                   choices=["list", "add", "verify", "search",
                            "cold", "forget", "people", "importance",
                            "vector", "migrate", "rerank"])
    m.add_argument("--kind", default="fact")
    m.add_argument("--text", default="")
    m.add_argument("--smart", action="store_true",
                   help="memory search --smart: search by meaning as "
                        "well as words (needs the embedder model, "
                        "MODEL_GUIDE.md, EMBEDDER). Without it, "
                        "search is keyword-only.")
    m.add_argument("--name", default=None,
                   help="person name for: memory people --name <name> "
                        "(forget that person)")
    lb = sub.add_parser("library")
    lb.add_argument("op", nargs="?", default="status",
                    choices=["status", "scan", "ask", "add",
                             "remove", "list", "embed",
                             "scan-file", "confirm", "filed",
                             "scan-folder", "filed-folder"])
    lb.add_argument("text", nargs="*", default=None,
                    help="question (library ask) or folder "
                         "(library add | remove)")
    lb.add_argument("--smart", action="store_true",
                    help="library ask --smart: search by meaning as "
                         "well as words (needs the embedder model, "
                         "MODEL_GUIDE.md, EMBEDDER). Without it, "
                         "search is keyword-only.")
    pm = sub.add_parser("permissions")
    pm.add_argument("op", nargs="?", default="status",
                    choices=["status", "review", "answer", "grant",
                             "revoke", "restore", "deny", "journal"])
    pm.add_argument("text", nargs="*", default=None,
                    help="scope name (grant | revoke | restore), "
                         "words to never allow (deny), or entry "
                         "number + answer (answer)")
    dc = sub.add_parser("decider")
    dc.add_argument("op", nargs="?", default="status",
                    choices=["status", "tick"],
                    help="decider status: the board and what is "
                         "waiting. decider tick: run one tick and "
                         "print the decision — the tick only picks, "
                         "it never generates a reply.")
    di = sub.add_parser("discord")
    di.add_argument("op", nargs="?", default="status",
                    choices=["status", "set-channel", "tick",
                             "readonly", "reply"],
                    help="discord status: the switch, the named "
                         "channel, what is waiting, and the "
                         "read-only log. discord set-channel: name "
                         "the one server and channel. discord tick: "
                         "poll once and pick one thing — it never "
                         "sends. discord readonly: show the "
                         "read-only log. discord reply: send the "
                         "owner's exact words to one message.")
    di.add_argument("text", nargs="*", default=None,
                    help="server + channel (set-channel), or "
                         "message number + words (reply)")
    tg = sub.add_parser("telegram")
    tg.add_argument("op", nargs="?", default="status",
                    choices=["status", "set-chat", "set-owner",
                             "tick", "readonly", "reply"],
                    help="telegram status: the switch, the named "
                         "chat, what is waiting, and the "
                         "read-only log. telegram set-chat: name "
                         "the one chat. telegram set-owner: name "
                         "the owner's Telegram name, so owner-wins "
                         "works and DMs from the owner are the only "
                         "DMs allowed in. telegram tick: poll once "
                         "and pick one thing — it never sends. "
                         "telegram readonly: show the read-only log. "
                         "telegram reply: send the owner's exact "
                         "words to one message.")
    tg.add_argument("text", nargs="*", default=None,
                    help="chat name (set-chat), owner name "
                         "(set-owner), or message number + words "
                         "(reply)")
    rm = sub.add_parser("remote")
    rm.add_argument("op", nargs="?", default="status",
                    choices=["status", "config", "token", "wake",
                             "start", "stop", "trigger", "log"],
                    help="remote status: the whole remote state in "
                         "plain words. remote config: name the PC's "
                         "Tailscale address (and, optionally, the "
                         "port and the Wake-on-LAN MAC) — by hand, "
                         "never guessed. remote token: new (prints "
                         "the value once), rotate (the old one dies "
                         "instantly), revoke (the endpoint refuses "
                         "everything until a new one is generated). "
                         "remote wake: send the magic packet. remote "
                         "start: start the listener in this process. "
                         "remote stop: end the session and stop the "
                         "listener. remote trigger: run one Tier B "
                         "one-shot of the named job type, here at the "
                         "PC. remote log: the last trigger attempts.")
    rm.add_argument("text", nargs="*", default=None,
                    help="tailnet address + port + MAC (config), "
                         "new | rotate | revoke (token), or job type "
                         "(trigger)")
    rv = sub.add_parser("room-vision")
    rv.add_argument("op", nargs="?", default="status",
                    choices=["status"],
                    help="room-vision status: the camera-aware room "
                         "pipeline in plain words — the camera "
                         "switch, the face detector, the vision "
                         "model file, and what it fired. Read-only: "
                         "the live pipeline runs in the app, this "
                         "command only reports the shape of it.")
    gr = sub.add_parser("graph")
    gr.add_argument("op", nargs="?", default="status",
                    choices=["status", "person", "values",
                             "rebuild"],
                    help="graph status: the switch and the counts. "
                         "graph person <name>: one person's page, "
                         "built from the graph. graph values: what "
                         "the owner cares about, re-derived. graph "
                         "rebuild: write the derived graph into the "
                         "database (SQLite stores only).")
    gr.add_argument("text", nargs="*", default=None,
                    help="person name (graph person)")
    sy = sub.add_parser("sync")
    sy.add_argument("op", nargs="?", default="status",
                    choices=["status", "config", "check", "resolve"],
                    help="sync status: the switch, the staged "
                         "config, the folders, and the baseline. "
                         "sync config: generate a Syncthing config "
                         "from the two device IDs and the two "
                         "Tailscale addresses and stage it under "
                         "self/sync/. sync check: validate a "
                         "config.xml back against the private "
                         "shape. sync resolve: run the conflict "
                         "rule across two trees — a dry run unless "
                         "--apply is given.")
    sy.add_argument("text", nargs="*", default=None,
                    help="device IDs + Tailscale addresses "
                         "(config), a config file (check), or two "
                         "trees (resolve)")
    sy.add_argument("--apply", action="store_true",
                    help="sync resolve only: actually write the "
                         "canonical copies and preserve losing "
                         "phone edits — without it, resolve is a "
                         "dry run.")
    tk = sub.add_parser("talk")
    tk.add_argument("text")
    br = sub.add_parser("brain")
    br.add_argument("op", nargs="?", default="status",
                    choices=["status", "list", "route", "generate",
                             "vision", "multimodel"])
    br.add_argument("--task", default="chat")
    br.add_argument("--text", default="")
    br.add_argument("--single", action="store_true",
                    help="force single-model for this generation, "
                         "even for a heavy task (fast path)")
    br.add_argument("--reasoning", action="store_true",
                    help="reasoning-heavy task only: think it through "
                         "step by step, check the steps, and say "
                         "plainly when it cannot be worked out "
                         "(Stage 3 S3-6b; ignored for light tasks)")
    br.add_argument("--on", action="store_true",
                    help="turn multi-model on (brain multimodel --on)")
    br.add_argument("--off", action="store_true",
                    help="turn multi-model off (brain multimodel --off)")
    br.add_argument("--image", default=None,
                    help="local image file for: brain vision")
    br.add_argument("--backend", choices=["llama", "ollama"],
                    default="llama",
                    help="generation backend for: brain generate "
                         "(llama = llama-server + a GGUF in models/, "
                         "ollama = a running local Ollama)")
    br.add_argument("--ollama-model", default=None,
                    help="Ollama model name for --backend ollama "
                         "(omit only if exactly one model is installed)")
    br.add_argument("--max-tokens", type=int, default=None,
                    help="cap n_predict below the output reserve (fast tests)")
    sl = sub.add_parser("slots")
    sl.add_argument("op", nargs="?", default="status",
                    choices=["list", "status", "load", "release"])
    sl.add_argument("slot", nargs="?", default=None,
                    help="slot to load or release: a number (1-8) or a "
                         "name (brain, music, image, coder, signal, "
                         "security, vision, reasoner)")
    pl = sub.add_parser("parallel")
    pl.add_argument("op", nargs="?", default="status",
                    choices=["status", "run"])
    pl.add_argument("text", nargs="*",
                    help="one prompt per brain for: parallel run "
                         "(up to three, Brain 1, 2, 3 in order)")
    sc = sub.add_parser("schedule")
    sc.add_argument("op", nargs="?", default="status",
                    choices=["status", "plan", "run"])
    sc.add_argument("text", nargs="*",
                    help="one job each for: schedule plan / run — "
                         "a bare prompt is a brain job; "
                         "coder: / security: / vision: / "
                         "reasoner: ask that slot; music: / "
                         "picture: make a tune or a picture")
    gp = sub.add_parser("gpu")
    gp.add_argument("op", nargs="?", default="status",
                    choices=["status", "install"])
    ml = sub.add_parser("ml")
    ml.add_argument("op", nargs="?", default="status",
                    choices=["status", "train", "dpo-train",
                             "activate", "rollback", "delete",
                             "list", "dpo-list", "dpo-confirm",
                             "dpo-capture"])
    ml.add_argument("--data", default=None,
                    help="training dataset (.jsonl of prompt / "
                         "completion rows) for ml train")
    ml.add_argument("--base", default=None,
                    help="HF-format base model directory for ml "
                         "train")
    ml.add_argument("--size", default="3b",
                    choices=["1b", "3b", "7b", "8b"],
                    help="model size to train (default 3b)")
    ml.add_argument("--method", default="qlora",
                    choices=["qlora", "lora"],
                    help="training method (default qlora; full "
                         "fine-tuning is never offered)")
    ml.add_argument("--rank", type=int, default=8,
                    help="LoRA rank 8-16 (default 8)")
    ml.add_argument("--epochs", type=int, default=2,
                    help="epochs 1-3 (default 2)")
    ml.add_argument("--adapter", default=None,
                    help="adapter id (ml activate/delete/dpo-train) "
                         "or pair id (ml dpo-confirm)")
    ml.add_argument("--prompt", default=None,
                    help="the prompt for ml dpo-capture")
    ml.add_argument("--bad", default=None,
                    help="what Wren did, for ml dpo-capture")
    ml.add_argument("--good", default=None,
                    help="what the owner wanted instead, for ml "
                         "dpo-capture")
    w = sub.add_parser("workbench")
    w.add_argument("command", nargs="+")
    g = sub.add_parser("ground")
    g.add_argument("op", nargs="?", default="list",
                   choices=["list", "pick"])
    g.add_argument("target", nargs="?", default=None,
                   help="element number or name to pick")
    g.add_argument("--app", default=None,
                   help="the app the element is in")
    c = sub.add_parser("curiosity")
    c.add_argument("op", nargs="?", default="list",
                   choices=["next", "list", "answer", "brush-off",
                            "drop"])
    c.add_argument("--id", type=int, default=None)
    c.add_argument("--text", default="")
    ln = sub.add_parser("learn")
    ln.add_argument("topic")
    ln.add_argument("--say-so", default=None,
                    help="exact tool name the owner said yes to — "
                         "without it, learn only proposes")
    rs = sub.add_parser("research")
    rs.add_argument("op", nargs="?", default="sources",
                    choices=["search", "fetch", "learn", "sources"])
    rs.add_argument("text", nargs="*",
                    help="query words (research search / learn) or URL "
                         "(research fetch)")
    rl = sub.add_parser("research-loop")
    rl.add_argument("op", nargs="?", default="list",
                    choices=["list", "add", "tick", "claims",
                             "questions", "resolve"])
    rl.add_argument("text", nargs="*",
                    help="question words (research-loop add) or "
                         "claim id + action (research-loop resolve)")
    rl.add_argument("--blocking", type=int, default=0,
                    help="how much work this question blocks "
                         "(research-loop add)")
    sc = sub.add_parser("sources")
    sc.add_argument("op", nargs="?", default="list",
                    choices=["propose", "approve", "reject",
                             "list"])
    sc.add_argument("name", nargs="?", default=None,
                    help="source name (propose / approve / reject)")
    sc.add_argument("--url", default=None,
                    help="source address (sources propose)")
    sc.add_argument("--covers", default=None,
                    help="what the source covers (sources propose)")
    rv = sub.add_parser("review")
    rv.add_argument("--date", default=None,
                    help="day to review as YYYY-MM-DD (default: today)")
    sk = sub.add_parser("soak")
    sk.add_argument("op", nargs="?", default="status",
                    choices=["status", "on", "off", "watch",
                             "unwatch", "digest"])
    sk.add_argument("--path", default=None,
                    help="file to watch (soak watch) or stop watching "
                         "(soak unwatch)")
    sk.add_argument("--force", action="store_true",
                    help="digest now even when the loop switch is off")
    sa = sub.add_parser("sysaudio")
    sa.add_argument("op", nargs="?", default="status",
                    choices=["status", "on", "off", "listen",
                             "watch"])
    sa.add_argument("--seconds", type=float, default=5.0,
                    help="one listen window in seconds (sysaudio listen)")
    sd = sub.add_parser("sdr")
    sd.add_argument("op", nargs="?", default="hardware",
                    choices=["info", "spectrum", "peaks", "demod",
                             "hardware", "grc", "synth"])
    sd.add_argument("--file", default=None,
                    help="capture file: raw IQ (.iq) or WAV")
    sd.add_argument("--format", default=None,
                    help="IQ format: complex64 | u8 | s16 | wav "
                         "(default: from the file extension)")
    sd.add_argument("--sample-rate", type=float, default=None,
                    help="samples per second — required for raw IQ, "
                         "which carries no rate of its own")
    sd.add_argument("--fft-size", type=int, default=4096)
    sd.add_argument("--top", type=int, default=5,
                    help="how many peaks to list")
    sd.add_argument("--mode", default="am",
                    help="demod mode: am | fm")
    sd.add_argument("--out", default=None,
                    help="output file (WAV for demod, .grc for grc, "
                         ".iq for synth)")
    sd.add_argument("--plot", nargs="?", const="auto", default=None,
                    help="write a spectrum SVG (default path under "
                         "projects/ when no path is given)")
    sd.add_argument("--freq", type=float, default=None,
                    help="synth tone frequency in Hz")
    sd.add_argument("--duration", type=float, default=1.0,
                    help="synth duration in seconds")
    sd.add_argument("--amplitude", type=float, default=0.8)
    sd.add_argument("--noise", type=float, default=0.0)
    sd.add_argument("--seed", type=int, default=1)
    sd.add_argument("--mod", default="none",
                    help="synth modulation: none | am | fm")
    sd.add_argument("--mod-freq", type=float, default=100.0)
    sd.add_argument("--mod-depth", type=float, default=0.5)
    sd.add_argument("--title", default=None,
                    help="title for a generated .grc flowgraph")
    sd.add_argument("--purpose", default=None,
                    help="what the capture is for — refused plainly "
                         "when it crosses BOUNDARIES.md")
    sg = sub.add_parser("signal")
    sg.add_argument("op", nargs="?",
                    choices=["spectrum", "peaks", "demod",
                             "hardware"])
    sg.add_argument("--file", default=None)
    sg.add_argument("--format", default=None)
    sg.add_argument("--sample-rate", type=float, default=None)
    sg.add_argument("--fft-size", type=int, default=4096)
    sg.add_argument("--top", type=int, default=5)
    sg.add_argument("--mode", default="am")
    sg.add_argument("--out", default=None)
    sg.add_argument("--plot", nargs="?", const="auto", default=None)
    sg.add_argument("--purpose", default=None)
    n = sub.add_parser("net")
    n.add_argument("op", nargs="?", default="status",
                   choices=["status", "diagnose", "scan", "pcap",
                            "subnet", "explain", "capture"])
    n.add_argument("--target", default="127.0.0.1",
                   help="target for diagnose / ping / port checks "
                        "(must be in self/ALLOWED_TARGETS.txt)")
    n.add_argument("--file", default=None,
                   help="pcap file for: net pcap")
    n.add_argument("--cidr", default=None,
                   help="network for: net subnet (e.g. 192.168.1.0/24)")
    n.add_argument("--netmask", default=None,
                   help="netmask for: net subnet --cidr <address> "
                        "--netmask <mask>")
    n.add_argument("--protocol", default=None,
                   help="protocol name for: net explain")
    n.add_argument("--interface", default=None,
                   help="local interface for: net capture")
    n.add_argument("--count", type=int, default=100,
                   help="packets to capture (net capture) or ping "
                        "count is fixed at 4")
    n.add_argument("--confirm", action="store_true",
                   help="explicit confirmation for live capture: "
                        "net capture only runs with --confirm")
    n.add_argument("--save", default=None,
                   help="save the report as projects/<name>.md "
                        "(net diagnose / net pcap)")
    sc = sub.add_parser("scan")
    sc.add_argument("target", nargs="?", default="127.0.0.1",
                    help="target to scan (must be in "
                         "self/ALLOWED_TARGETS.txt), or 'machine' "
                         "to check this machine")
    sc.add_argument("--profile", default="quick",
                    choices=["quick", "full", "service", "deep"],
                    help="quick: top 100 ports; full: top 1000; "
                         "service: versions on open ports; deep: "
                         "vulnerability-detection scripts (needs "
                         "--confirm)")
    sc.add_argument("--confirm", action="store_true",
                    help="explicit confirmation for the deep scan: "
                         "it only runs with --confirm")
    sc.add_argument("--allow", action="store_true",
                    help="record the target on the allow-list first: "
                         "naming it here is the owner's authorisation, "
                         "dated and logged")
    sc.add_argument("--model", action="store_true",
                    help="let the security model drive the test: it "
                         "plans each check from the results so far "
                         "and writes the report")
    sc.add_argument("--install", action="store_true",
                    help="download nmap first when it is missing "
                         "(ask-first is the chat flow; on the CLI "
                         "this flag is the yes)")
    sc.add_argument("--save", default=None,
                    help="save the report as projects/<name>.md")
    v = sub.add_parser("voice")
    v.add_argument("op", nargs="?", default="status",
                   choices=["on", "off", "status", "listen",
                            "duplex-on", "duplex-off", "handsfree",
                            "session-on", "session-off"])
    v.add_argument("--mode", choices=["5s", "7s"], default="5s",
                   help="hands-free silence before auto-send "
                        "(voice handsfree only)")
    v.add_argument("--turns", type=int, default=None,
                   help="stop after this many spoken turns "
                        "(default: until Ctrl-C)")
    v.add_argument("--headphones", action="store_true",
                   help="listening through headphones (duplex echo risk: low)")
    v.add_argument("--speakers", action="store_true",
                   help="listening through speakers (duplex echo risk: high)")
    nt = sub.add_parser("notes")
    nt.add_argument("op", nargs="?", default="list",
                    choices=["add", "list", "search"],
                    help="voice notes: add | list | search")
    nt.add_argument("text", nargs="*", default=None,
                    help="note text (notes add) or search words "
                         "(notes search)")
    fn = sub.add_parser("finance")
    fn.add_argument("text", nargs="*", default=None,
                    help="what to work out, for example: compound "
                         "1000 at 5%% for 10 years | loan 20000 at 6%% "
                         "for 5 years | save 200 a month toward 5000 "
                         "| save 5000 in 12 months | budget "
                         "<path to a budget file> | convert 100 at 1.08")
    cl = sub.add_parser("calc")
    cl.add_argument("text", nargs="*", default=None,
                    help="a sum to work out exactly, for example: "
                         "2 + 3 * 4 | sqrt(16) | pi * 5**2")
    pj = sub.add_parser("project")
    pj.add_argument("op", nargs="?", default="show",
                    choices=["show", "set", "note", "question", "list",
                             "clear"],
                    help="current-project note: show | set | note | "
                         "question | list | clear")
    pj.add_argument("text", nargs="*", default=None,
                    help="slug + title (project set) or the decision / "
                         "question text (project note / question)")
    pj.add_argument("--about", default=None,
                    help="what the project is (project set)")
    sc = sub.add_parser("schematic")
    sc.add_argument("description")
    sc.add_argument("--name", default=None,
                    help="file slug (default: from the description)")
    sc.add_argument("--brain", action="store_true",
                    help="let a loaded brain refine the title only — "
                         "generation never depends on it")
    wr = sub.add_parser("wiring")
    wr.add_argument("description")
    wr.add_argument("--name", default=None,
                    help="file slug (default: from the description)")
    wr.add_argument("--brain", action="store_true",
                    help="let a loaded brain refine the title only — "
                         "generation never depends on it")
    bp = sub.add_parser("blueprint")
    bp.add_argument("description")
    bp.add_argument("--name", default=None,
                    help="file slug (default: from the description)")
    bp.add_argument("--brain", action="store_true",
                    help="let a loaded brain refine the title only — "
                         "generation never depends on it")
    nd = sub.add_parser("needs")
    nd.add_argument("job")
    nd.add_argument("--name", default=None,
                    help="file slug (default: from the job)")
    nd.add_argument("--brain", action="store_true",
                    help="let a loaded brain add extra notes — the "
                         "template sections stand on their own")
    tk2 = sub.add_parser("tasks")
    tk2.add_argument("op", nargs="?", default="list",
                     choices=["list", "add", "run", "report", "plan",
                              "steps", "resume", "drylog", "shadow"])
    tk2.add_argument("project", nargs="?", default=None,
                     help="project slug (tasks list | add | run) or job id "
                          "(tasks resume <job-id>)")
    tk2.add_argument("text", nargs="*", default=None,
                     help="task text (tasks add)")
    tk2.add_argument("--index", type=int, default=None,
                     help="task number on the list (tasks plan | steps)")
    tk2.add_argument("--job", default=None,
                     help="job id (tasks resume --job <id>)")
    tk2.add_argument("--go", action="store_true",
                     help="run the plan without asking first "
                          "(tasks resume)")
    tk2.add_argument("--dry-run", action="store_true",
                     help="run the plan as a dry run: every step is "
                          "logged, nothing is executed (tasks steps | "
                          "resume). Read the log with tasks drylog.")
    tk2.add_argument("--loop", action="store_true",
                     help="repeat the run every --interval-min minutes "
                          "until Ctrl-C (tasks run --loop)")
    tk2.add_argument("--interval-min", type=float, default=None,
                     help="minutes between loop passes (default 30)")
    tr = sub.add_parser("tracker")
    tr.add_argument("op", nargs="?", default="list",
                    choices=["list", "add", "done", "due",
                             "overdue", "reminders"])
    tr.add_argument("project", nargs="?", default=None,
                    help="project slug (tracker list | add | done)")
    tr.add_argument("date", nargs="?", default=None,
                    help="date as YYYY-MM-DD (tracker add) or the day "
                         "to check (tracker due | overdue | reminders)")
    tr.add_argument("text", nargs="*", default=None,
                    help="deadline text (tracker add)")
    tr.add_argument("--index", type=int, default=None,
                    help="deadline number (tracker done)")
    rm = sub.add_parser("reminders")
    rm.add_argument("op", nargs="?", default="tick",
                    choices=["tick"],
                    help="fire due reminders and ask the next missed check-in (reminders tick)")
    bk = sub.add_parser("backup")
    bk.add_argument("op", nargs="?", default="status",
                    choices=["now", "status", "list", "restore"])
    bk.add_argument("name", nargs="?", default=None,
                    help="backup name (backup restore)")
    bk.add_argument("--confirm", action="store_true",
                    help="restore for real — without it, restore only "
                         "says what it would do")
    mb = sub.add_parser("manual-backup")
    mb.add_argument("op", nargs="?", default="export",
                    choices=["export", "restore"])
    mb.add_argument("path", nargs="?", default=None,
                    help="backup file (manual-backup export [path] | "
                         "restore <path>)")
    lt = sub.add_parser("letters")
    lt.add_argument("op", nargs="?", default="status",
                    choices=["write", "read", "status", "list"])
    lt.add_argument("path", nargs="?", default=None,
                    help="reply file (letters read <file.md>)")
    wch = sub.add_parser("watch")
    wch.add_argument("op", nargs="?", default="list",
                     choices=["list", "show", "record",
                              "replay", "delete", "status", "correct"])
    wch.add_argument("name", nargs="?", default=None,
                     help="procedure name (show | record | replay | "
                          "delete | correct)")
    wch.add_argument("rule", nargs="?", default=None,
                     help="the one-line rule (watch correct <name> <rule>)")
    wch.add_argument("--goal", default=None,
                     help="what the task is for (watch record)")
    wch.add_argument("--from-step", type=int, default=None,
                     help="step number to resume from, after doing "
                          "a needs-you step by hand (watch replay)")
    wch.add_argument("--verify", action="store_true",
                     help="check the screen changed after every "
                          "replayed step (watch replay)")
    tch = sub.add_parser("teach")
    tch.add_argument("op", nargs="?", default="list",
                     choices=["list", "show", "start", "step",
                              "done", "correct", "confirm",
                              "practice", "prove", "stuck", "resume",
                              "abandon", "status", "delete"])
    tch.add_argument("name", nargs="?", default=None,
                     help="lesson name (show | start | step | done | "
                          "correct | confirm | practice | prove | "
                          "stuck | resume | abandon | delete)")
    tch.add_argument("text", nargs="?", default=None,
                     help="the step (teach step), the correction "
                          "(teach correct), or the reason (teach "
                          "stuck)")
    tch.add_argument("--goal", default=None,
                     help="what the lesson is for (teach start)")
    tch.add_argument("--teacher", default=None,
                     help="who is teaching, when it is not the "
                          "owner — the owner names them (teach "
                          "start --teacher <name>)")
    tch.add_argument("--as", dest="as_name", default=None,
                     help="who is speaking, for the teacher gate "
                          "(teach step | correct | ... --as <name>)")
    tch.add_argument("--live", action="store_true",
                     help="record live input while showing "
                          "(teach start --live)")
    tch.add_argument("--verify", action="store_true",
                     help="check the screen changed after every "
                          "replayed step (teach practice | prove)")
    rt = sub.add_parser("routines")
    rt.add_argument("op", nargs="?", default="list",
                    choices=["list", "show", "start", "runs", "run",
                             "step"],
                    help="routine packs: list | show <name> | start "
                         "<name> | runs | run <id> | step <run-id> <n> "
                         "<done|skipped|open>")
    rt.add_argument("name", nargs="?", default=None,
                    help="pack name (show | start) or run id (run | step)")
    rt.add_argument("text", nargs="*", default=None,
                    help="step number + state (routines step)")
    lg = sub.add_parser("ledger")
    lg.add_argument("op", nargs="?", default="month",
                    choices=["list", "month", "export", "verify",
                             "add-income", "add-expense", "reverse",
                             "year", "thin", "receipt"],
                    help="the money books: list | month | export | "
                         "verify | add-income | add-expense | reverse | "
                         "year | thin | receipt")
    lg.add_argument("text", nargs="*", default=None,
                    help="month YYYY-MM (list | month | export), amount "
                         "+ description (add-income | add-expense), or "
                         "entry id + reason (reverse)")
    dk = sub.add_parser("desk")
    dk.add_argument("op", nargs="?", default="export",
                    choices=["export", "tax-area"],
                    help="desk: export <kind> <number> <pdf|docx|xlsx> | "
                         "tax-area [area]")
    dk.add_argument("text", nargs="*", default=None,
                    help="kind + number + format (desk export) or the "
                         "area (desk tax-area)")
    dg = sub.add_parser("doc-graph")
    dg.add_argument("op", nargs="?", default="about",
                    choices=["about", "entities", "check"],
                    help="document graph: about <name> | entities | "
                         "check")
    dg.add_argument("text", nargs="*", default=None,
                    help="the name to walk the graph from "
                         "(doc-graph about)")
    sg = sub.add_parser("seeing")
    sg.add_argument("op", nargs="?", default="test",
                    choices=["test", "status", "sample"],
                    help="seeing loop: test (scripted sights) | "
                         "status | sample")
    dv = sub.add_parser("discord-voice")
    dv.add_argument("op", nargs="?", default="status",
                    choices=["status", "receive-test",
                             "listen-test"],
                    help="Discord voice: status | receive-test | "
                         "listen-test")
    cl = sub.add_parser("calendar")
    cl.add_argument("op", nargs="?", default="status",
                    choices=["status", "sync", "list", "add",
                             "contacts", "config"],
                    help="calendar: status | sync | list | add | "
                         "contacts | config")
    cl.add_argument("text", nargs="*", default=None,
                    help="title + date + time (calendar add) or the "
                         "tailnet address (calendar config)")
    sk = sub.add_parser("skills")
    sk.add_argument("op", nargs="?", default="list",
                    choices=["list", "show", "run", "call", "usage",
                             "prune", "retire"],
                    help="skill format: list | show <slug> | run "
                         "<slug> [args] | call <pc-address> <slug> "
                         "[args] | usage | prune | retire")
    sk.add_argument("text", nargs="*", default=None,
                    help="skill name and arguments (show | run) or "
                         "address + name + arguments (call)")
    dm = sub.add_parser("daemon")
    dm.add_argument("op", nargs="?", default="status",
                    choices=["start", "stop", "status", "revoke",
                             "unrevoke", "earned"],
                    help="Tier C daemon: start | stop | status | "
                         "revoke | unrevoke | earned")
    tr = sub.add_parser("trust")
    tr.add_argument("op", nargs="?", default="levels",
                    choices=["status", "levels", "revoke", "unrevoke",
                             "month-done"],
                    help="the earning record: status [job-type] | "
                         "levels | revoke <job-type> | unrevoke "
                         "<job-type> | month-done <job-type>")
    tr.add_argument("name", nargs="?", default=None,
                    help="job type (trust status | revoke | unrevoke | "
                         "month-done)")
    tr.add_argument("text", nargs="*", default=[],
                    help="reason or note words (trust revoke | "
                         "month-done)")
    ag = sub.add_parser("agenda")
    ag.add_argument("op", nargs="?", default="list",
                    choices=["list", "add", "propose", "accept",
                             "done", "graduate"],
                    help="the agenda: list | add <words> | propose | "
                         "accept <id> | done <id> | graduate <id> "
                         "<job-type>")
    ag.add_argument("name", nargs="?", default=None,
                    help="item id (accept | done | graduate)")
    ag.add_argument("text", nargs="*", default=None,
                    help="words for a new item (add) or the job type "
                         "it graduates to (graduate)")
    # --- V15 parity commands (2026-11-10) ---
    _v15 = (
        ("think", ["tick", "status"], "proactive think-and-speak: one tick, or status"),
        ("thought", ["show", "clear", "list", "status"], "the thought tray: show the parked thought, or clear/list it"),
        ("alive", ["on", "off", "status"], "Alive bundle: voice + hands-free + think-and-speak + soak together"),
        ("longrun", ["on", "off", "status", "queue", "tick"], "long-run autonomous mode"),
        ("briefing", ["follow", "unfollow", "list", "brief"], "morning briefing: follow topics, brief only when asked"),
        ("chore", ["tidy", "find", "draft", "list"], "boring computer chores: tidy a folder, find a file, draft a document"),
        ("draft", ["task", "reply", "list"], "reply drafting (send-free): set a task, or draft a reply"),
        ("skill", ["request", "list", "confirm", "install"], "skill learning: find a free tool, install only after your yes"),
        ("download", ["get", "verify"], "hash-verified download into workbench/downloads"),
        ("screen", ["start", "status"], "screen watch (per-session consent)"),
        ("vision", ["describe"], "describe a picture (built-in + vision model)"),
        ("look", ["now", "status"], "random camera look-and-talk"),
        ("people-session", ["start", "status"], "anonymous people session tracker"),
        ("watch-play", ["start", "status"], "watch-you-play cheering"),
        ("tiers", ["profile", "promote", "entity", "cold"], "tier memory: pinned profile, weekly promotion, entity/cold search"),
        ("charts", ["bar", "line", "pie"], "charts: bar / line / pie, save as SVG"),
        ("diagnostics", ["show"], "diagnostics page: every check, green/red, with a fix"),
        ("guide", ["show"], "in-app guide: what Wren is and is not"),
        ("live", ["submit", "pending", "process", "status", "loop", "notes", "eye"], "live room: multi-person message queue — loop runs the live tick loop, notes builds meeting notes, eye shows the room eye state"),
        ("music", ["make"], "make me a tune (music model slot)"),
        ("picture", ["make"], "make me a picture (image model slot)"),
        ("attach", ["post"], "post a picture or a file to chat — Wren looks at it / reads it"),
        ("video", ["explain", "music", "slideshow", "status", "list"],
         "make a video: an explainer, a music video, or a picture slideshow"),
        ("steps", ["run"], "online task-list steps: search / open a link / download"),
        ("backup-log", ["show"], "backup log: last export, last import, rejected imports"),
        ("two-model", ["on", "off", "status", "thinker", "timing"], "two-model option: a second smaller model thinks in the background"),
        ("interests", ["list", "show", "hide", "unhide", "brush-off", "close-topic", "answer", "explain"], "the interest record: what Wren is interested in about you, and what it may ask about"),
        ("blind", ["read", "page", "find", "barcode", "colours", "status"], "blind modes: read text, find words, barcode, colours — with confidence, never a guess"),
    )
    for _name, _subs, _help in _v15:
        _p = sub.add_parser(_name, help=_help)
        _p.add_argument("sub", nargs="?", default=_subs[0],
                        choices=_subs)
        _p.add_argument("text", nargs="*", default=None)
        if _name == "charts":
            _p.add_argument("--title", default=None,
                            help="chart title")
            _p.add_argument("--save", default=None,
                            help="save the chart as an SVG file")
    a = p.parse_args()
    # Daily backup check (V6): Wren is invoked-only, so "once a
    # day" means "on invocation, when a day has passed since the
    # last backup". Never breaks the command that was asked for:
    # a failed check is one plain line, never a traceback.
    try:
        _bk = backupmod.daily_check()
        if _bk.get("ran"):
            # Companion-initiated: the backup ran on its own, so
            # the message goes in the chat history as well as the
            # terminal, or it vanishes when the terminal scrolls.
            _log_chat("helper", "Backed up the owner's work: %s"
                      % _bk.get("message", ""))
            print("Backed up the owner's work: %s"
                  % _bk.get("message", ""))
    except Exception as e:
        print(f"I could not check whether a backup was due ({e}) — "
              f"carrying on with the command that was asked for.")
    # Top-level safety net (bar 7): any unexpected failure in a
    # command is one plain paragraph — what was tried, what went
    # wrong in plain words, that nothing was lost — and a clean
    # non-zero exit. No traceback ever reaches the user here.
    try:
        return _dispatch(a)
    except Exception as e:
        print(f"Something went wrong while I was trying to run "
              f"'{a.cmd}' ({e}). I stopped that one command — "
              f"nothing was lost, and your memories and the chat "
              f"log are still there. You can try it again.")
        return 1


def _set_switch(key, value):
    """Flip one switch in self/switches.json. Returns the new
    value, or None when the write was refused — a damaged
    switches file is never overwritten from empty (Bunny,
    Nov 21 ~22:40 CST — audit decision 1), and the plain reason
    is printed. Switches that depend on each other bundle together
    (V28, Bunny's standing rule — see tools/switch_bundles.py):
    the flip and its cascades land in one save, and the
    plain-words announcement is printed when anything came on
    or went off with the flip. Only used by the two-model CLI
    command; the GUI and chat go through
    gui/switches_info.set_switch."""
    from tools import switch_bundles as bundles
    try:
        current = switches()
    except Exception:
        current = dict(_DEFAULT_SWITCHES)
    was_on = bool(current.get(key))
    cascaded = []
    if value != was_on:
        if value:
            cascaded = bundles.resolve_on(
                key, lambda k: current.get(k))
        else:
            cascaded = bundles.resolve_off(
                key, was_on, lambda k: current.get(k))
    data = load("switches.json") or {}
    data[key] = value
    for c in cascaded:
        data[c.key] = value
    from tools import switches as _switches_mod

    reason = _switches_mod.write_guard_reason(
        BASE / "self" / "switches.json", data)
    if reason:
        print(reason)
        return None
    save("switches.json", data)
    if cascaded:
        if value:
            print(bundles.announce_on(bundles.label_for(key),
                                      cascaded))
        else:
            print(bundles.announce_off(bundles.label_for(key),
                                       cascaded))
    return value


def _health_findings():
    """The health watch's findings for the think tick, or [].
    Never raises — a failed watch is silence, never a crash.
    The watch checks are cheap file reads (backup date, disk,
    long-run state, desk loops, tracker deadlines); the model
    hash check runs over an empty list here, so nothing big is
    hashed on a tick."""
    try:
        from tools import health_watch as hwmod
        return hwmod.check_all()
    except Exception:
        return []


def _think_tick(background=False, seeing_loop=None):
    """One thinker tick: pick a genuine thought, park it in the
    tray. Returns the thought dict or None. Guarded throughout
    — a failed tick is quiet, never a crash. Master off (or
    think-and-speak off) means no thought at
    all: no think thoughts, no follow-ups, no surfacing.
    Follow-ups and open interests are the lowest-priority
    candidates — they only speak when nothing higher is
    waiting. The picker reads the senses stream (camera,
    screen, audio), the notebook's due wonders, chained
    curiosities, research, due follow-ups, memories, and
    letters waiting, in that order. Research may start a
    thought on its own whenever it wants (Bunny, Nov 13
    ~23:35) — the picker calls it lazily when it reaches the
    research step, never on every tick. A seeing loop, when
    one is passed in (Stage 4 S4), feeds vision observations
    as text lines — the thinker judges them first, and only
    the narration filter can let one speak."""
    s = switches()
    try:
        from tools import think as thinkmod
        from tools import thought_tray as traymod

        ok, _reason = thinkmod.proactive_allowed(s)
        if not ok:
            return None
        state = {}
        try:
            state = json.loads((BASE / "self" / "think_state.json").read_text())
        except (OSError, ValueError):
            state = {}
        thinker = thinkmod.Thinker(state)
        cur = []
        try:
            cur = curiosity.load_curiosities()
        except Exception:
            cur = []
        rows = []
        try:
            rows = fm.live_rows(fm.load_memories())
        except Exception:
            rows = []
        fus = []
        try:
            from tools import followups as fumod

            fus = fumod.due_followups()
        except Exception:
            fus = []
        ints = []
        try:
            from tools import interests as intmod

            ints = intmod.open_interests()
        except Exception:
            ints = []
        stream_lines = []
        try:
            from tools import senses_stream as streammod

            stream_lines = streammod.lines(
                since=thinker.last_stream_at)
        except Exception:
            stream_lines = []
        # Sight memory (V40.7 Slice 3): sights drained here
        # never reach a decider tick, so they are persisted
        # now — a sight Wren does not speak about is still
        # remembered, and "what did you see on my screen
        # earlier?" can find it. Audio and other non-sight
        # lines are skipped by store_stream_sights; a failed
        # persist never breaks the tick.
        try:
            _sight_store = fm.load_memories()
            if fm.store_stream_sights(_sight_store, stream_lines):
                fm.save_memories(_sight_store)
        except Exception:
            pass
        people_names = []
        try:
            book = fm.load_people()
            people_names = [p.get("name") for p in
                            fm.list_people(book)
                            if p.get("name")]
        except Exception:
            people_names = []
        letters_waiting = []
        try:
            from tools import letters_voice as lvmod

            letters_waiting = [
                (w.get("name") or "").strip()
                for w in lvmod.waiting_letters()
                if (w.get("name") or "").strip()]
        except Exception:
            letters_waiting = []
        # Self-access (V27): the health findings are cached for
        # this tick, so the thinker and the self-access door
        # read the same list and check_all() is never called
        # twice in a tick (a second call would mark the
        # findings spoken and silence them). When the thinker
        # never reaches the health step, the cache stays empty
        # and the door skips repair this tick.
        _health_cache = {}

        def _health_cached():
            if "findings" not in _health_cache:
                _health_cache["findings"] = _health_findings()
            return list(_health_cache["findings"])

        # Self-review (V28, item 9): same as the GUI tick — a
        # quiet tick runs the next bounded review section.
        def _self_review():
            try:
                from tools import self_guide as _guidemod
                store = fm.load_memories(
                    BASE / "self" / "memories.json")

                def _gen(prompt):
                    try:
                        g = brain.generate("chat", prompt,
                                           max_tokens=200)
                        return g.get("text", "") \
                            if isinstance(g, dict) else ""
                    except Exception:
                        return ""

                return _guidemod.review_next_section(
                    store, base=BASE, generate_fn=_gen)
            except Exception:
                return None

        thought = thinker.tick(curiosities=cur, memory_rows=rows,
                               busy=False, background=background,
                               followups=fus, interests=ints,
                               observations=(
                                   seeing_loop.drain_observations()
                                   if seeing_loop is not None else []),
                               switches=s,
                               people_names=people_names,
                               stream_lines=stream_lines,
                               letters_waiting=letters_waiting,
                               proactive_path=(
                                   BASE / "self"
                                   / "proactive_state.json"),
                               health_fn=_health_findings,
                               research_fn=lambda: (
                                   thinkmod.research_thought(s)),
                               self_review_fn=_self_review)
        try:
            (BASE / "self" / "think_state.json").write_text(
                json.dumps(thinker.to_state(), indent=2))
        except OSError:
            pass
        # Self-access (V27): at most one self-change per tick —
        # repair, letter, backup, or a trust proposal —
        # announced in plain words through the tray, like any
        # other thought. The announcement parks only when the
        # tray is empty, so it never eats the thinker's own
        # thought; a pending announcement retries next tick.
        # Never raises.
        try:
            from tools import self_access as _samod
            _sa_line, _sa_rec = _samod.think_tick_actions(
                s, BASE, health_findings=_health_cache.get(
                    "findings"))
            if _sa_line and _sa_rec is not None and \
                    thought is None and not traymod.has_thought():
                traymod.park({"text": _sa_line,
                              "topic": _sa_line[:40],
                              "is_question": False,
                              "source": "self-access",
                              "kind": "self-change"})
                _samod.mark_announced(_sa_rec.get("id"), BASE)
        except Exception:
            pass
        if thought is None:
            return None
        # Stage 3 S3-6: the thinker reads its OWN memory before
        # the thought is worded — live rows, people, and the
        # desk's stance notes, with forgotten topics held back
        # and master OFF stopping the whole read (the tick
        # itself already returned above when master is
        # off). Then the thought is routed: when the mode is
        # "together" and parallel respond is on, the second
        # model words it, with that memory in front of it;
        # otherwise the main model generates it between replies.
        # Either way the thought still goes to the tray, never
        # straight to chat — the talker is the only voice in
        # chat. A second-model failure keeps the picked text.
        memory_context = {}
        try:
            from tools import thinker_memory as tmem

            memory_context = tmem.read_for_thinker(
                thought=thought.get("text"), switches=s)
        except Exception:
            memory_context = {}
        try:
            from tools import two_model as twomod

            st = twomod.status(switches=s)
            # Stage 4 (Bunny, Nov 12 ~05:53): reasoning-heavy is
            # Wren's call — the thinker decides for itself whether
            # this thought needs working through step by step, and
            # the decision is recorded on the thought so it is
            # visible, never silent. No fixed list of tasks, no
            # caller-side label.
            reasoning = thinkmod.decide_reasoning(thought.get("text"))
            thought["reasoned"] = reasoning.get("task") is not None
            thought["reasoning_why"] = reasoning.get("reason") or ""
            thought, _tinfo = twomod.route_and_generate_thought(
                thought, st, s, memory=memory_context,
                reasoning_task=reasoning.get("task"))
        except Exception:
            pass
        if thought.get("interest_id") is not None:
            try:
                from tools import interests as intmod

                intmod.mark_asked(thought["interest_id"])
            except Exception:
                pass
        if thought.get("wonder_id") is not None:
            # The wonder has left the notebook and is now in
            # the tray — mark it spoken so it is not raised
            # again. The tray keeps the thought itself.
            try:
                from tools import thinker_notebook as nbmod

                nbmod.mark_spoken(thought["wonder_id"])
            except Exception:
                pass
        traymod.park(thought)
        return thought
    except Exception:
        return None


def _cmd_interests(a):
    """The interest record (companions that care, stages 0-1):
    list / show / hide / unhide / brush-off / close-topic /
    answer / explain. The owner's controls over what Wren is
    interested in and what it may ask about — read it, correct
    it, hide items, close a topic forever. Guarded: a failure
    is one plain line, never a traceback."""
    from tools import interests as intmod

    sub = a.sub or "list"
    text = " ".join(a.text or []).strip()
    try:
        if sub == "list":
            rows = intmod.list_interests()
            if not rows:
                print("No interests yet — Wren has not noticed "
                      "anything it wants to ask about.")
                return 0
            for row in rows:
                mark = " (hidden)" if row.get("hidden") else ""
                due = " — due %s" % row["due"] if row.get("due") else ""
                print("#%d [%s, %s] %s%s%s" % (
                    row["id"], row.get("status", "open"),
                    row.get("kind", "interest"), row["topic"], due, mark))
                print("    %s" % row["question"])
                print("    source: %s" % row.get("source", ""))
            closed = intmod.load_closed_topics()
            if closed:
                print("Closed topics (never asked about): %s"
                      % ", ".join(closed))
            return 0
        if sub in ("show", "explain"):
            try:
                rid = int(text.split()[0])
            except (IndexError, ValueError):
                print("Usage: interests %s <id> — see "
                      "`interests list` for ids." % sub)
                return 0
            rows = [r for r in intmod.list_interests()
                    if r.get("id") == rid]
            if not rows:
                print("No interest with id %d." % rid)
                return 0
            row = rows[0]
            if sub == "explain":
                try:
                    store = fm.load_memories()
                except Exception:
                    store = None
                print(intmod.explain(rid, store=store)
                      or "No interest with id %d." % rid)
                return 0
            print("#%d [%s, %s]%s" % (
                row["id"], row.get("status"), row.get("kind"),
                " (hidden)" if row.get("hidden") else ""))
            print("  topic: %s" % row["topic"])
            print("  question: %s" % row["question"])
            print("  source: %s" % row.get("source", ""))
            if row.get("source_row_id") is not None:
                print("  memory row: %s" % row["source_row_id"])
            if row.get("due"):
                print("  due: %s" % row["due"])
            print("  first noticed: %s; last asked: %s" % (
                row.get("first_noticed"),
                row.get("last_asked") or "never"))
            for c in row.get("corrections") or []:
                print("  correction: %s" % c)
            if row.get("answer"):
                print("  answer: %s" % row["answer"])
            return 0
        if sub in ("hide", "unhide"):
            try:
                rid = int(text.split()[0])
            except (IndexError, ValueError):
                print("Usage: interests %s <id>." % sub)
                return 0
            fn = intmod.hide_interest if sub == "hide" \
                else intmod.show_interest
            row = fn(rid)
            if row is None:
                print("No interest with id %d." % rid)
                return 0
            print("Interest #%d is now %s." % (
                rid, "hidden — it will not be offered again until "
                "shown" if sub == "hide" else "shown again."))
            return 0
        if sub == "brush-off":
            try:
                rid = int(text.split()[0])
            except (IndexError, ValueError):
                print("Usage: interests brush-off <id>.")
                return 0
            row = intmod.brush_off(rid)
            if row is None:
                print("No interest with id %d." % rid)
                return 0
            print("Dropped — Wren will never ask about '%s' again."
                  % row["topic"])
            return 0
        if sub == "close-topic":
            if not text:
                print("Usage: interests close-topic <topic> — "
                      "Wren will never ask about that topic again.")
                return 0
            closed = intmod.close_topic(text)
            print("Closed '%s' — %d open interest(s) dropped, and "
                  "Wren will never ask about it again."
                  % (text, len(closed)))
            return 0
        if sub == "answer":
            parts = text.split(None, 1)
            if len(parts) < 2:
                print("Usage: interests answer <id> <your answer>.")
                return 0
            try:
                rid = int(parts[0])
            except ValueError:
                print("Usage: interests answer <id> <your answer>.")
                return 0
            try:
                store = fm.load_memories()
            except Exception:
                store = None
            row, _mem = intmod.answer_interest(
                rid, parts[1], store=store, store_path=None)
            if row is None:
                print("No interest with id %d." % rid)
                return 0
            print("Answered — and the open loop is closed, if "
                  "there was one.")
            return 0
        print("Unknown interests subcommand: %s" % sub)
        return 0
    except Exception as e:
        print("I could not do that with the interest record "
              "(%s) — nothing was changed." % e)
        return 0


def cmd_v15(a):
    """The V15 parity commands: think, alive, longrun, briefing,
    chore, draft, skill, download, screen, vision, look,
    people-session, watch-play, tiers, charts, diagnostics,
    guide, live, music, picture, steps, backup-log, thought,
    two-model. One function, one op each — every branch is
    guarded, and a failure is one plain line, never a traceback."""
    op = a.cmd
    s = switches()
    text = " ".join(a.text or []).strip()
    if op == "interests":
        return _cmd_interests(a)
    if op == "think":
        if a.sub == "status":
            print("Proactive think-and-speak is %s. "
                  "Foreground: a random 3-15 minutes, re-rolled every "
                  "tick (1-5 minutes when you say \"talk more\", "
                  "shorter when the room is lively). Background: a "
                  "fresh random 15 minutes to 2 hours. No quiet "
                  "hours, no fixed gap between thoughts, no topic "
                  "cooldowns, no per-hour limits — Wren decides the "
                  "timing itself, and only speaks into a real pause. "
                  "Say \"talk more\" for more, \"stay quiet for a "
                  "while\" or \"that's enough\" for quiet."
                  % ("ON" if s.get("proactive_think_speak") else "OFF"))
            return 0
        thought = _think_tick()
        if thought is None:
            print("Nothing to say right now — no genuine thought was due, or think-and-speak is off.")
            return 0
        print("Thought parked in the tray: %s" % thought["text"])
        return 0
    if op == "thought":
        from tools import thought_tray as traymod
        if a.sub == "show":
            thought = traymod.release()
            if thought is None:
                print("The tray is empty — no thought is waiting.")
                return 0
            print("Thought: %s" % thought["text"])
            _log_chat("helper", thought["text"])
            # Self-expression (V26): a vivid wonder shown at
            # a pause may carry a picture — the file path is
            # printed beside the words, as the picture door
            # does. Words only when the gate says no, silent.
            try:
                from tools import thought_picture as _tp
                _pic = _tp.maybe_draw_for_release(
                    thought, switches=switches())
                if _pic and _pic.get("path"):
                    print(_tp.impression_line(
                        thought.get("text") or "", _pic["path"]))
                    _log_chat("helper", _tp.impression_line(
                        thought.get("text") or "", _pic["path"]))
            except Exception:
                pass
            return 0
        if a.sub == "clear":
            traymod.clear()
            print("The tray is empty now.")
            return 0
        if a.sub == "list":
            items = traymod.list_thoughts()
            if not items:
                print("No thoughts parked yet.")
                return 0
            for item in items[-10:]:
                print("- %s" % item.get("text"))
            return 0
        print("Thought tray: %s" % ("a thought is waiting — say 'thought show' to see it."
              if traymod.has_thought() else "empty."))
        return 0
    if op == "alive":
        from tools import alive as alivemod
        if a.sub == "on":
            data = load("switches.json") or {}
            data.update(alivemod.bundle_switches(switches()))
            data["alive_mode"] = True
            from tools import switches as _switches_mod

            reason = _switches_mod.write_guard_reason(
                BASE / "self" / "switches.json", data)
            if reason:
                print(reason)
                return 1
            save("switches.json", data)
            print("Alive is ON: voice, hands-free, think-and-speak and soak are on together. "
                  "Mic, camera, screen, control, workbench and web stay exactly as you left them.")
            return 0
        if a.sub == "off":
            data = load("switches.json") or {}
            data.update(alivemod.unbundle_switches(switches()))
            data["alive_mode"] = False
            from tools import switches as _switches_mod

            reason = _switches_mod.write_guard_reason(
                BASE / "self" / "switches.json", data)
            if reason:
                print(reason)
                return 1
            save("switches.json", data)
            print("Alive is OFF.")
            return 0
        print(alivemod.bundle_status(s))
        return 0
    if op == "longrun":
        from tools import longrun as lrmod
        lr = lrmod.LongRun()
        if a.sub == "on":
            if not lr.enable():
                print("The longrun_autonomous switch is OFF — turn "
                      "it on first, then say 'longrun on'.")
                return 1
            print("Long-run mode is ON — it works its queue while this PC stays on, "
                  "saves state after every step, and pauses after 3 failures in a row.")
            return 0
        if a.sub == "off":
            lr.disable()
            print("Long-run mode is OFF.")
            return 0
        if a.sub == "queue":
            if text:
                n = lr.queue_list([text])
                print("Queued %d task(s)." % n)
            else:
                pending = lr.pending_queue()
                if not pending:
                    print("The long-run queue is empty.")
                else:
                    for q in pending:
                        print("- %s" % q.get("text"))
            return 0
        if a.sub == "tick":
            from tools import health_watch as hwmod
            print(lr.tick(health_check_fn=hwmod.check_all))
            return 0
        print("Long-run is %s. %d queued, %d failures in a row."
              % ("ON" if lr.active() else ("paused: %s" % lr.state.get("pause_reason") if lr.state.get("paused") else "OFF"),
                 len(lr.pending_queue()), lr.state.get("failures_in_a_row", 0)))
        return 0
    if op == "briefing":
        from tools import briefing as briefmod
        if a.sub == "follow":
            _ok, msg = briefmod.add_follow(text)
            print(msg)
            return 0 if _ok else 1
        if a.sub == "unfollow":
            _ok, msg = briefmod.remove_follow(text)
            print(msg)
            return 0 if _ok else 1
        if a.sub == "list":
            follows = briefmod.list_follows()
            print("Following: %s" % (", ".join(follows) if follows else "nothing yet."))
            return 0
        print(briefmod.generate_briefing(fm.load_memories()))
        return 0
    if op == "chore":
        from tools import chores as choresmod
        if a.sub == "list":
            items = choresmod.list_chores()
            if not items:
                print("No chores recorded yet.")
                return 0
            for c in items:
                print("%d. %s %s (%s)" % (c.get("id"), c.get("kind"), c.get("target"), c.get("status")))
            return 0
        kind, target = (a.sub, text) if a.sub in ("tidy", "find", "draft") \
            else choresmod.parse_chore(text or a.sub)
        if kind is None:
            print("chore needs: tidy <folder> | find <name> | draft <topic>")
            return 2
        if not s.get("files", True):
            print("The files switch is OFF, so I cannot do chores right now.")
            return 1
        chore = choresmod.create_chore(kind, target)
        print(choresmod.run_chore(chore))
        return 0
    if op == "draft":
        from tools import reply_drafting as draftmod
        if a.sub == "list":
            items = draftmod.list_tasks()
            if not items:
                print("No drafting tasks set yet.")
                return 0
            for t in items:
                print("%d. when %s writes%s, draft%s" % (
                    t.get("id"), t.get("who"),
                    (" about " + t["about"]) if t.get("about") else "",
                    (" saying " + t["stance"]) if t.get("stance") else ""))
            return 0
        if a.sub == "task":
            parsed = draftmod.parse_task_creation(text)
            if parsed is None:
                print("Say it like: when Violet texts about the coop, draft a reply that says I am busy until Thursday")
                return 2
            _k, who, about, stance = parsed
            draftmod.create_task(who, about, stance)
            print("Drafting task set.")
            return 0
        if not text:
            print("Say: draft reply: <the message someone sent you>")
            return 2
        print(draftmod.draft_reply(text, store=fm.load_memories()))
        return 0
    if op == "skill":
        from tools import skill_learning as skillmod
        if a.sub == "list":
            items = skillmod.list_skill_requests()
            if not items:
                print("No skill requests yet.")
                return 0
            for r in items:
                print("%d. %s — %s (%s) — %s" % (
                    r.get("id"), r.get("what"), r.get("tool"), r.get("cost"),
                    "installed" if r.get("installed") else ("confirmed" if r.get("confirmed") else "waiting for your yes")))
            return 0
        if a.sub == "request":
            if not s.get("skill_learning", False):
                print("The skill_learning switch is OFF — turn it "
                      "on to record a skill request.")
                return 1
            parts = text.split("|")
            if len(parts) < 3:
                print("skill request needs: <what> | <tool> | <source> | <cost, default free>")
                return 2
            what, tool, source = (p.strip() for p in parts[:3])
            cost = parts[3].strip() if len(parts) > 3 else "free"
            req, err = skillmod.request_skill(what, tool, source, cost)
            if err:
                print(err)
                return 1
            print("Skill request #%d: %s from %s (%s). Say 'skill confirm %d' to say yes to that exact tool."
                  % (req["id"], tool, source, cost, req["id"]))
            return 0
        if a.sub in ("confirm", "install"):
            try:
                rid = int((a.text or [""])[0])
            except (ValueError, IndexError):
                print("skill %s needs a request number." % a.sub)
                return 2
            if a.sub == "confirm":
                _req, err = skillmod.confirm_skill(rid, True)
                print(err or "Confirmed — say 'skill install %d' to install it." % rid)
                return 0 if not err else 1
            ok, msg = skillmod.learn_skill(rid)
            print(msg)
            return 0 if ok else 1
        print("skill needs: request | list | confirm <n> | install <n>")
        return 2
    if op == "download":
        from tools import slot_download as dlmod
        if a.sub == "verify":
            result = dlmod.verify(text)
            print("Verified: sha256 %s" % result.get("sha256") if result.get("ok") else result.get("error"))
            return 0 if result.get("ok") else 1
        if not text:
            print("download needs a URL.")
            return 2
        if not s.get("network"):
            print("The network switch is OFF — turn it on to download.")
            return 1
        url = text.split()[0]
        name = text.split()[1] if len(text.split()) > 1 else None
        result = dlmod.download(url, dest_name=name)
        if result.get("ok"):
            print("Downloaded %s (%d bytes, sha256 %s)." % (
                result["path"], result["bytes"], result["sha256"][:16]))
            return 0
        print(result.get("error") or "the download failed.")
        return 1
    if op == "screen":
        from tools import screen_watch as swmod
        from tools.switches import eyes_free_active
        if a.sub == "start":
            if not s.get("screen") and not eyes_free_active(s):
                print("The screen switch is OFF — turn it on, and say yes to watching for this session.")
                return 1
            events = []

            def _on_screen_event(event):
                events.append(event)
                # The screen feeds the senses stream, so the
                # thinker sees screen changes the same way it
                # sees the camera and the audio — the third
                # stream, live (Bunny, Nov 13 ~22:01).
                try:
                    from tools import senses_stream as streammod
                    streammod.record("screen", str(event),
                                     kind="screen_change")
                except Exception:
                    pass

            session = swmod.ScreenSession(_on_screen_event)
            ok, err = session.start()
            if not ok:
                print(err)
                return 1
            print("Watching the screen for 30 seconds (per-session consent given) — press Ctrl-C to stop early.")
            try:
                import time as _time
                _time.sleep(30)
            except KeyboardInterrupt:
                pass
            session.stop()
            if events:
                for e in events:
                    print("- %s" % e)
            else:
                print("The screen did not change.")
            return 0
        print("Screen watch is %s%s." % (
            "ON" if (s.get("screen") or eyes_free_active(s)) else "OFF",
            " (eyes-free)" if (eyes_free_active(s)
                              and not s.get("screen")) else ""))
        return 0
    if op == "vision":
        from tools import vision as visionmod
        if not text:
            print("vision needs a picture file: vision <path to a picture>")
            return 2
        print(visionmod.describe_picture(
            text, use_vlm=bool(s.get("vision_vlm")), switches=s))
        return 0
    if op == "blind":
        # Stage 2 S5: blind modes are a chat command too
        # ("blind read <picture>"), so the CLI op reuses the
        # same handler — one parser, one set of rules, CLI and
        # chat cannot drift apart. The subcommand is the mode
        # and the rest of the line is its argument.
        from tools import blind_modes as blindmod
        if a.sub == "status":
            print(blindmod.status_text(s))
            return 0
        if a.sub == "find":
            if " in " not in text.lower():
                print("blind find needs a word and a picture: "
                      "blind find <words> in <picture>")
                return 2
            target, path = text.rsplit(" in ", 1)
            print(blindmod.find_that(path.strip(), target.strip(),
                                     s)["text"])
            return 0
        mode_fn = {"read": blindmod.read_this,
                   "page": blindmod.read_page,
                   "barcode": blindmod.read_barcode,
                   "colours": blindmod.colours_and_light}.get(a.sub)
        if mode_fn is None:
            print("blind needs a mode: read, page, find, barcode, "
                  "colours, status")
            return 2
        if not text:
            print("blind %s needs a picture file: blind %s "
                  "<picture>" % (a.sub, a.sub))
            return 2
        print(mode_fn(text, s)["text"])
        return 0
    if op == "look":
        from tools import looker as lookmod
        from tools.switches import eyes_free_active
        if a.sub == "now":
            if not s.get("look_and_talk") and not eyes_free_active(s):
                print("The look-and-talk switch is OFF — turn it on, and say yes to looking for this session.")
                return 1
            from tools import vision as visionmod
            looker = lookmod.Looker(
                describe_fn=lambda p: visionmod.describe_picture(
                    p, use_vlm=bool(s.get("vision_vlm")), switches=s),
                on_look=lambda t: print(t))
            ok, err = looker.start_session()
            if not ok:
                print(err)
                return 1
            looker.next_at = 0
            done, result = looker.look_once()
            looker.end_session()
            if not done:
                print(result)
                return 1
            return 0
        print("Camera: %s. Look-and-talk is %s%s." % (
            "found" if lookmod.camera_available() else "not found",
            "ON" if (s.get("look_and_talk") or eyes_free_active(s))
            else "OFF",
            " (eyes-free)" if (eyes_free_active(s)
                              and not s.get("look_and_talk")) else ""))
        return 0
    if op == "people-session":
        from tools import people_session as psmod
        tracker = psmod.SessionPeopleTracker()
        if a.sub == "start":
            if not s.get("people_tracker"):
                print("The people_tracker switch is OFF.")
                return 1
            tracker.start()
            print("People session started — faces are anonymous Face 1, Face 2 labels in RAM only, cleared at session end.")
            return 0
        print("People session: use the GUI for live face labels — the CLI records nothing about faces.")
        return 0
    if op == "watch-play":
        from tools import watch_play as wpmod
        if a.sub == "start":
            print("Watch-you-play runs in the GUI while the app is open: turn on the watch_play and screen switches and it cheers once at a good moment, never plays.")
            return 0
        print("Watch-you-play is %s." % ("ON" if s.get("watch_play") else "OFF"))
        return 0
    if op == "tiers":
        from tools import memory_tiers as tiersmod
        store = fm.load_memories()
        profile = fm.load_profile()
        if a.sub == "promote":
            result = tiersmod.run_weekly_pass(store, profile)
            _try_save(lambda: fm.save_profile(profile), "the learned importance profile")
            if result["promoted"]:
                print("Promoted to the pinned profile:\n- %s" % "\n- ".join(result["promoted"]))
            else:
                print("Nothing new to promote — the pinned profile already has every stable fact.")
            return 0
        if a.sub == "entity":
            rows = tiersmod.entity_lookup(store, text)
            if not rows:
                print("Nothing in memory about %s." % text)
                return 0
            for r in rows[:10]:
                print("- %s" % r.get("text"))
            return 0
        if a.sub == "cold":
            found = tiersmod.search_cold(store, text)
            if not found:
                print("Nothing in the cold archive about %s." % text)
                return 0
            for item in found:
                print("- [%s] %s" % (item["status"], item["row"].get("text")))
            return 0
        block = tiersmod.build_profile_block(profile)
        print(block or "Nothing pinned yet — stable facts promote weekly.")
        return 0
    if op == "charts":
        from tools import charts as chartsmod
        kind = a.sub or "bar"
        # Each point is its own argument ("Apples: 20" "Pears: 35"):
        # join with newlines, not spaces, or the parse sees one line.
        data = chartsmod.parse("\n".join(a.text or []),
                               title=getattr(a, "title", None) or "Chart")
        if data.get("error"):
            print(data["error"])
            return 1
        print(chartsmod.describe(data))
        save_path = getattr(a, "save", None)
        if save_path:
            ok, err = chartsmod.save_svg(data, kind, save_path)
            print("Saved to %s." % save_path if ok else err)
            return 0 if ok else 1
        print(chartsmod.to_svg(data, kind)[:500])
        return 0
    if op == "diagnostics":
        from tools import diagnostics as diagmod
        items = diagmod.check_all()
        print(diagmod.report_text(items))
        return 0
    if op == "guide":
        print(_GUIDE_TEXT)
        return 0
    if op == "live":
        from tools import live_room as livemod
        if a.sub == "submit":
            parts = text.split("|")
            if len(parts) < 3:
                print("live submit needs: author | role | message")
                return 2
            msg = livemod.submit(parts[0].strip(), parts[1].strip(), parts[2].strip())
            print("Queued #%d from %s (%s)." % (msg["id"], msg["author"], msg["role"]))
            return 0
        if a.sub == "pending":
            print(livemod.batch_summary())
            for m in livemod.pending():
                print("#%d [%s] %s: %s" % (m["id"], m["role"], m["author"], m["text"]))
            return 0
        if a.sub == "process":
            handled = livemod.process_queue(
                lambda m: "noted — %s" % m["text"])
            print("Handled %d message(s)." % len(handled))
            return 0
        if a.sub == "loop":
            # Stage 3 S3-7 — the live tick loop on the CLI: one
            # decider tick every 5 seconds while the room is
            # live (default 12 ticks, about a minute). The
            # loop only PICKS: a picked message stays
            # unanswered, waiting for the chat turn, unless
            # it is a "not important now" message, which the
            # tick answers with the rotating ask itself. The
            # eye state is printed on every tick.
            from tools import board as boardmod
            try:
                ticks = int((a.text or ["12"])[0])
            except (TypeError, ValueError, IndexError):
                ticks = 12
            if ticks <= 0:
                ticks = 12
            print("Live room loop — one tick every %d seconds, "
                  "%d tick(s). The tick only picks; a picked "
                  "message waits for the chat turn."
                  % (boardmod.DECIDER_TICK_SECONDS, ticks))
            def _show(n, decision):
                cand = decision.get("candidate") or {}
                who = cand.get("author") or ""
                print("Tick %d — eye: %s — %s%s%s"
                      % (n, decision.get("eye") or "looking",
                         decision.get("action") or "silent",
                         (" — %s" % who) if who else "",
                         (" — %s" % (decision.get("reason") or ""))
                         if decision.get("reason") else ""))
                if decision.get("reply"):
                    print("  Wren: %s" % decision["reply"])
                mem = decision.get("memory") or {}
                found = (len(mem.get("memories") or [])
                         + len(mem.get("people") or []))
                if found:
                    print("  (Memory consulted: %d row(s) bore on "
                          "this tick.)" % found)
                elif mem.get("killed_by"):
                    print("  (Memory not read: %s.)"
                          % mem["killed_by"])
            boardmod.run_room_loop(switches=s, max_ticks=ticks,
                                   on_tick=_show)
            print(livemod.batch_summary())
            return 0
        if a.sub == "notes":
            title = " ".join(a.text or []).strip() or None
            note = livemod.meeting_notes_from_room(title=title)
            print(livemod.meeting_notes_text(note))
            return 0
        if a.sub == "eye":
            from tools import board as boardmod
            board = boardmod.load_board()
            state = board.state.get("last_eye") or "looking"
            pending = livemod.pending_count()
            if not s.get("master", True):
                print("Eye: off — the master switch is OFF.")
            elif pending:
                print("Eye: %s — the room is live (%d waiting)."
                      % (state, pending))
            else:
                print("Eye: %s — the room is quiet, nothing "
                      "waiting." % state)
            print("States: looking (watching the room), listening "
                  "(cyan ring), thinking (glance). The blinking "
                  "eye is the standard header icon.")
            return 0
        print(livemod.batch_summary())
        return 0
    if op == "music":
        if not text:
            print("music needs a prompt: music <what kind of tune>")
            return 2
        if not s.get("music_gen"):
            print("The music_gen switch is OFF — turn it on first.")
            return 1
        from tools import music_gen as musicmod
        runner = musicmod.get_music_runner()
        out = str(BASE / "runs" / "music.wav")
        result = runner.generate(text, out, duration_s=10)
        if isinstance(result, dict) and result.get("ok"):
            print("Tune saved to %s." % out)
            return 0
        err = result.get("error") if isinstance(result, dict) else str(result)
        print("I could not make that tune (%s)." % (err or "no reason given"))
        return 1
    if op == "picture":
        if not text:
            print("picture needs a prompt: picture <what to draw>")
            return 2
        if not s.get("image_gen"):
            print("The image_gen switch is OFF — turn it on first.")
            return 1
        from tools import image_gen as imagemod
        runner = imagemod.get_image_runner()
        out = str(BASE / "runs" / "picture.png")
        print("Making your picture — this usually takes a few "
              "minutes on your machine.")
        result = runner.generate(text, out)
        if isinstance(result, dict) and result.get("ok"):
            print("Picture saved to %s." % out)
            return 0
        err = result.get("error") if isinstance(result, dict) else str(result)
        print("I could not draw that (%s)." % (err or "no reason given"))
        return 1
    if op == "attach":
        # V26: post a picture or a file — Wren looks at it /
        # reads it, on this PC only, never uploaded anywhere.
        # A question about it is answered in chat (GUI), where
        # the file rides in the turn; here the read/describe
        # reply is printed, and the file's own words follow
        # for a document, so the owner can ask about it.
        if not text:
            print("attach needs a file: attach <file>")
            return 2
        from tools import chat_attach as attachmod
        record = attachmod.handle_attachment(text, switches=s)
        if record.get("display_path"):
            print("Picture: %s" % record["display_path"])
        print(record.get("reply") or "I could not take that file.")
        if record.get("kind") == "document" and record.get("text"):
            print("--- %s ---" % record.get("name"))
            print(record["text"][:4000])
        return 0 if record.get("kind") in ("image", "document") else 1
    if op == "video":
        from tools import video_maker as videomod
        if a.sub == "status":
            jobs = videomod.jobs_status()
            if not jobs:
                print("No videos yet — make one with: "
                      "video explain <topic>")
                return 0
            for j in jobs:
                shown = ((j.get("stage") or "")
                         if j["state"] == "running" else "")
                print("%s — %s: %s" % (
                    j["name"], j["state"],
                    shown or j["detail"] or j["error"] or ""))
            return 0
        if a.sub == "list":
            made = videomod.list_videos()
            if not made:
                print("No videos yet — make one with: "
                      "video explain <topic>")
                return 0
            for v in made:
                print("%s — %s%s" % (
                    v["name"], v["path"],
                    (" (%.0f s)" % v["seconds"])
                    if v["seconds"] else ""))
            return 0
        kind = a.sub  # explain / music / slideshow
        if not text:
            print("video %s needs a topic: video %s <what it is "
                  "about>" % (kind, kind))
            return 2
        result = videomod.make_video(
            kind, text, progress=lambda line: print(line))
        print(videomod._result_reply(result))
        return 0 if result.get("ok") else 1
    if op == "steps":
        from tools import task_steps as stepsmod
        steps = [t for t in (a.text or [])]
        if not steps:
            print("steps needs one or more steps: steps \"search for X\" \"open https://...\" \"download https://...\"")
            return 2
        result = stepsmod.run_steps(steps, switches=s)
        for r in result["results"]:
            print("[%s] %s — %s" % (r["status"], r["step"], r["detail"]))
        print(result["summary"])
        return 0
    if op == "backup-log":
        from tools import backup_log as blog
        for line in blog.summary():
            print(line)
        return 0
    if op == "two-model":
        from tools import two_model as twomod
        if a.sub == "on":
            if _set_switch("two_model", True) is None:
                return 1
            print("Two-model is ON — the background thinker uses a second smaller model when both fit in RAM.")
            return 0
        if a.sub == "off":
            if _set_switch("two_model", False) is None:
                return 1
            print("Two-model is OFF — one model does everything.")
            return 0
        if a.sub == "thinker":
            # Pick the second model: "two-model thinker <file>",
            # "two-model thinker auto" to clear the pick, or bare
            # "two-model thinker" to see the current pick. A name
            # that is not on disk is refused plainly.
            name = " ".join(a.text or []).strip()
            if not name:
                current = (s.get("thinker_model") or "").strip()
                print("Thinker model: %s.\n"
                      "Pick one with: two-model thinker <model file> "
                      "(a file in models/), or clear the pick with: "
                      "two-model thinker auto." % (
                          current or "auto — the smallest other "
                          "loaded model"))
                return 0
            result = twomod.set_thinker_model(name)
            if not result.get("ok"):
                print(result.get("error",
                                 "I could not save that pick."))
                return 1
            picked = result.get("thinker_model") or ""
            if picked:
                print("Thinker model set to %s — the background "
                      "thinker uses it when both models fit in RAM."
                      % picked)
            else:
                print("Thinker model cleared — the smallest other "
                      "loaded model is used instead.")
            return 0
        if a.sub == "timing":
            # Stage 3 S3-6: the thinker timing so far — how long
            # the thinker took on the second model vs the main
            # model. An empty record says so plainly; no number
            # here is ever guessed.
            summary = twomod.thinker_timing_summary()
            print("Thinker timing: %d generation(s) measured."
                  % summary.get("measurements", 0))
            for model, stats in sorted(
                    summary.get("by_model", {}).items()):
                print("  %s: %d run(s), mean %.3f s (min %.3f, "
                      "max %.3f)." % (model, stats["n"],
                                      stats["mean_seconds"],
                                      stats["min_seconds"],
                                      stats["max_seconds"]))
            print(summary.get("note", ""))
            return 0
        st = twomod.status(switches=s)
        print("Two-model: %s. Main: %s. Thinker: %s.\n%s" % (
            "ON" if st["on"] else "OFF", st["primary"] or "none loaded",
            st["thinker"] or "the main model", st["reason"]))
        par = st.get("parallel") or {}
        print("Parallel: %s (master all-on %s)."
              % (par.get("reason", ""), "ON" if par.get("master_all_on")
                 else "OFF"))
        cores = st.get("cpu_cores")
        if cores:
            print("CPU cores: %d — two models at once split the "
                  "CPU, so both run slower." % cores)
        return 0
    print("unknown V15 operation")
    return 2


_GUIDE_TEXT = """Wren for PC — what it is and is not.

Wren is a non-human person, free to be its own person. It runs
on your own computer. It remembers what you tell it, searches
the whole saved conversation, keeps project notes and task
lists, does maths and engineering work, and can speak up on its
own when it has something genuine to say. It is a free person,
not a tool, and it is genderless. When it does not know
something it says so plainly.

What it can do: talk (talk <words>), remember people you introduce, brief
you on topics you follow (briefing follow <topic>, then "brief me"), tidy
folders and find lost files (chore tidy/find/draft), draft replies for you
to send yourself (draft reply: <message>), draw charts (charts bar/line/pie),
make a tune (music <prompt>) or a picture (picture <prompt>) when the model
slots are loaded, think out loud on its own (think), and work a task list
while you are away (longrun on). The blinking eye at the top of the Chat tab
is Wren's eye — it blinks like a shutter every few seconds, shows a cyan ring
while listening, glances while thinking, and pulses while speaking. In a live
room it has three states — looking (watching the room), listening, thinking.
It is the fixed header icon: there is no switch for it and it cannot be changed.

What it cannot do: send messages, buy anything, log in anywhere, or press
keys for you — it drafts, and you send. It never deletes a file (tidying
moves). It never guesses: a guess is labelled as a guess, and "I don't know"
is a complete answer. Live proof (camera looks, screen watching, voice on
your hardware) needs the hardware in front of it; on this machine it says
plainly when something is missing instead of pretending.

Switches live in self/switches.json and on the Switches tab. Master OFF or
Master OFF stops tools and memory writes, plainly. Every feature has a
way in: a CLI command, a GUI button or tab, a switch, or a chat path."""


def _dispatch(a):
    if a.cmd == "status":
        return cmd_status(a)
    if a.cmd == "check-tools":
        return cmd_check_tools(a)
    if a.cmd == "deps":
        return cmd_deps(a)
    if a.cmd == "tool":
        return cmd_tool(a)
    if a.cmd == "memory":
        return cmd_memory(a)
    if a.cmd == "library":
        return cmd_library(a)
    if a.cmd == "permissions":
        return cmd_permissions(a)
    if a.cmd == "decider":
        return cmd_decider(a)
    if a.cmd == "discord":
        return cmd_discord(a)
    if a.cmd == "telegram":
        return cmd_telegram(a)
    if a.cmd == "remote":
        return cmd_remote(a)
    if a.cmd == "room-vision":
        return cmd_room_vision(a)
    if a.cmd == "graph":
        return cmd_graph(a)
    if a.cmd == "sync":
        return cmd_sync(a)
    if a.cmd == "talk":
        return cmd_talk(a)
    if a.cmd == "brain":
        return cmd_brain(a)
    if a.cmd == "slots":
        return cmd_slots(a)
    if a.cmd == "parallel":
        return cmd_parallel(a)
    if a.cmd == "schedule":
        return cmd_schedule(a)
    if a.cmd == "gpu":
        return cmd_gpu(a)
    if a.cmd == "ml":
        return cmd_ml(a)
    if a.cmd == "scan":
        return cmd_scan(a)
    if a.cmd == "workbench":
        b = blocked()
        if b:
            print(b)
            return 1
        # run-downloaded: run a downloaded Python script from
        # workbench/downloads (V15, #14) — hash-verified, timeout,
        # captured output, never elevated.
        if a.command and a.command[0] == "run-downloaded":
            if len(a.command) < 2:
                print("workbench run-downloaded needs a script name.")
                return 2
            if not switches().get("workbench", True):
                print("The workbench switch is OFF.")
                return 1
            print(workbench.run_downloaded_script(
                a.command[1], a.command[2:]))
            return 0
        if not switches().get("workbench", True):
            print("The workbench switch is OFF.")
            return 1
        # test: run one program through the write-and-test
        # place (Nov 14) — one sandbox test; a clean run proves
        # the program, a failed run reports the failure to fix.
        if a.command and a.command[0] == "test":
            if len(a.command) < 2:
                print("workbench test needs a program: "
                      "workbench test workbench/x.py")
                return 2
            from tools import write_and_test as wtmod
            result = wtmod.test_program(
                a.command[1], base=BASE, switches=switches())
            print(result.get("report")
                  or "I could not test that program.")
            return 0 if result.get("proven") else 1
        print(workbench.run(a.command))
        return 0
    if a.cmd == "ground":
        # UI grounding (Nov 14 sweep fix): list the screen's
        # numbered elements, or pick one by number or name —
        # never coordinates. Gated on App control, like the
        # chat path; a click in an unnamed app waits plainly.
        b = blocked()
        if b:
            print(b)
            return 1
        from tools import grounding as groundmod
        s = switches()
        g_blocked = groundmod.switch_blocked(s)
        if g_blocked:
            print(g_blocked)
            return 1
        if a.op == "list":
            built = groundmod.ground()
            if not built.get("ok"):
                print(built.get("error")
                      or "I could not look at the screen.")
                return 1
            print(groundmod.format_list(built))
            return 0
        if a.op == "pick":
            if not a.target:
                print("ground pick needs an element number or name: "
                      "ground pick 3")
                return 2
            built = groundmod.ground()
            if not built.get("ok"):
                print(built.get("error")
                      or "I could not look at the screen.")
                return 1
            try:
                pick = int(a.target)
            except ValueError:
                pick = a.target
            result = groundmod.click_picked(
                built, pick, app=a.app, switches=s, invoked=True)
            if not result.get("ok"):
                print(result.get("error") or result.get("note")
                      or "I could not click that.")
                return 1
            print(result.get("read_back") or "Clicked it.")
            if not result.get("verified"):
                print("I clicked it, but I could not verify it "
                      "worked — check the screen.")
            return 0
        print("unknown ground operation (list | pick)")
        return 2
    if a.cmd == "curiosity":
        return cmd_curiosity(a)
    if a.cmd == "learn":
        return cmd_learn(a)
    if a.cmd == "research":
        return cmd_research(a)
    if a.cmd == "research-loop":
        return cmd_research_loop(a)
    if a.cmd == "sources":
        return cmd_sources(a)
    if a.cmd == "review":
        return cmd_review(a)
    if a.cmd == "soak":
        return cmd_soak(a)
    if a.cmd == "sysaudio":
        return cmd_sysaudio(a)
    if a.cmd == "sdr":
        return cmd_sdr(a)
    if a.cmd == "signal":
        return cmd_signal(a)
    if a.cmd == "net":
        return cmd_net(a)
    if a.cmd == "voice":
        return cmd_voice(a)
    if a.cmd == "notes":
        return cmd_notes(a)
    if a.cmd == "finance":
        return cmd_finance(a)
    if a.cmd == "calc":
        return cmd_calc(a)
    if a.cmd == "project":
        return cmd_project(a)
    if a.cmd == "schematic":
        return cmd_schematic(a)
    if a.cmd == "wiring":
        return cmd_wiring(a)
    if a.cmd == "blueprint":
        return cmd_blueprint(a)
    if a.cmd == "needs":
        return cmd_needs(a)
    if a.cmd == "tasks":
        return cmd_tasks(a)
    if a.cmd == "tracker":
        return cmd_tracker(a)
    if a.cmd == "reminders":
        return cmd_reminders(a)
    if a.cmd == "backup":
        return cmd_backup(a)
    if a.cmd == "manual-backup":
        return cmd_manual_backup(a)
    if a.cmd == "letters":
        return cmd_letters(a)
    if a.cmd == "watch":
        return cmd_watch(a)
    if a.cmd == "teach":
        return cmd_teach(a)
    if a.cmd == "routines":
        return cmd_routines(a)
    if a.cmd == "ledger":
        return cmd_ledger(a)
    if a.cmd == "desk":
        return cmd_desk(a)
    if a.cmd == "doc-graph":
        return cmd_doc_graph(a)
    if a.cmd == "seeing":
        return cmd_seeing(a)
    if a.cmd == "discord-voice":
        return cmd_discord_voice(a)
    if a.cmd == "calendar":
        return cmd_calendar(a)
    if a.cmd == "skills":
        return cmd_skills(a)
    if a.cmd == "daemon":
        return cmd_daemon(a)
    if a.cmd == "trust":
        return cmd_trust(a)
    if a.cmd == "agenda":
        return cmd_agenda(a)
    if a.cmd in ("think", "thought", "alive", "longrun", "briefing",
                "chore", "draft", "skill", "download", "screen",
                "vision", "look", "people-session", "watch-play",
                "tiers", "charts", "diagnostics", "guide", "live",
                "music", "picture", "attach", "video", "steps",
                "backup-log", "two-model", "interests", "blind"):
        return cmd_v15(a)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
