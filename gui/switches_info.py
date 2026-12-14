"""Switches for the GUI: every switch, its plain explanation,
and the same flip the CLI does.

The GUI never keeps its own copy of a switch. Reading goes to
self/switches.json (merged over the same defaults main.py uses);
writing goes through the same functions the CLI commands use —
voice.set_voice / set_duplex, system_audio.set_system_audio,
soak.set_soak, brain.set_multimodel — or, for the plain on/off
switches, an atomic write of the same file. Flipping a switch
here and flipping it in the CLI are the same act on the same
file, so the two can never disagree.

``switches_path`` is a test hook only; production passes none.
"""

import json
from pathlib import Path

from tools import brain, safe_io
from tools import switches as switches_mod
from tools import image_gen as imagegen_mod
from tools import music_gen as musicgen_mod
from tools import soak as soakmod
from tools import system_audio as sysaudio_mod

BASE = Path(__file__).resolve().parent.parent
SWITCHES_FILE = BASE / "self" / "switches.json"

# Defaults when the file or a key is missing — the same shape as
# main.py's _DEFAULT_SWITCHES, plus multi-model, which defaults
# ON (see tools/brain.py: the policy is the default).
_DEFAULTS = {
    "master": True, "network": False,
    "security": True, "soak_digest": False, "tools": True,
    "system_audio": False, "voice": False, "duplex_listening": False,
    # --- voice separation (ported from Neuro Sentin PC 2026-11-09):
    # Guest Voice 1/2/3, session-only. Off by default.
    "voice_session": False,
    # --- watch and listen to the screen with me (V28, Bunny
    # Nov 16 ~00:27 CST, her words): the screen-listening mode.
    # ON = the echo canceller is off for the microphone and the
    # PC's own sound is listened to as well, so Wren hears what
    # the PC is playing and can talk about it with her. OFF =
    # the canceller is on and only her voice is heard, kept
    # separate. Default OFF. The Master switch still stops the whole mode;
    # voice_session still gates listening overall.
    "watch_and_listen": False,
    # --- save pictures Wren wants to remember (V40.10, Bunny
    # Dec 7 ~22:37 CST): Wren can save a picture of the screen
    # or the camera when it (or the owner) decides it is worth
    # remembering, with a label saying why. Deliberate saves
    # only — never continuous recording. Default OFF.
    "save_pictures": False,
    # --- stream replies (V40.10): how replies come out —
    # "auto" (default: the door decides — live + short streams,
    # deep/complex thinks fully first), "on" (always stream),
    # "off" (never stream). A stored string, not a checkbox
    # switch: the segmented Stream replies row on the Switches
    # tab is its only writer.
    "stream_replies": "auto",
    # --- initiative (V40.10): Wren acts on its own ideas.
    # Default OFF.
    "initiative": False,
    # --- reach out (V40.10): Wren contacts people on its own
    # initiative. Default OFF.
    "reach_out": False,
    # --- money actions (V40.10, real-companion rule, Bunny
    # Dec 7 ~23:22 CST): Wren can control money and financial
    # stuff, buy/post/send/login/delete — ONLY when Bunny asks.
    # Default OFF. The switch is the gate; Bunny's asking is
    # the authorization. Initiative never moves money on its own.
    "money_actions": False,
    # --- tracker + backups (V6): local-only, on by default ---
    "reminders": True, "auto_backup": True,
    # --- project-note extraction (V12, parity G1): the second
    # generation that files a project turn's decisions in the
    # project note. OFF by default, like the other three builds.
    "project_note_extract": False,
    # --- watch & learn (V6): a watching capability. NO SWITCH
    # (2026-11-09: the owner's explicit ask is the gate).
    # --- hands-free (V5 base, hands-free worker) ---
    "handsfree": False, "handsfree_mode": "5s",
    "multimodel": True,
    "avatar": True, "avatar_motion": True, "avatar_size": "half",
    # --- avatar variant (V37): which body the avatar shows —
    # "new" (the new body, default) or "signal" (the original
    # Signal Wren body). A stored string, not a checkbox switch:
    # the Original/New segmented row on the Chat tab is its only
    # writer, like avatar_size. Unknown values fall back to "new".
    "avatar_variant": "new",
    # --- steps engine (Stage 1, automation): master + the
    # per-capability switches. ALL default OFF; the Master
    # switch still stops all of them.
    "automation": False, "browser_control": False,
    "app_control": False, "background_jobs": False,
    # --- Unattended access (Stage 5, pulled forward
    # 2026-11-11): when ON, any named job type runs without
    # asking, earned or not (Bunny, Nov 11 ~23:57 CST — the
    # earning gate was removed). Default OFF. The Master
    # switch still stops it.
    "unattended": False,
    # --- Discord text (Stage 2, S4): one server, one text
    # channel, as Wren's own bot account. Default OFF.
    "discord_text": False,
    # --- Telegram text (Stage 5, S4): one chat, as Wren's own
    # bot account. Default OFF.
    "telegram_text": False,
    # --- Remote access (Stage 5, S5): the phone messages Wren
    # and it runs things on the home PC, over the Tailscale
    # mesh only, token-authenticated. Default OFF: a remote
    # trigger runs a job on her PC from her phone, so the
    # switch is genuinely needed. The endpoint listens only
    # when this switch AND master AND automation are all ON.
    "remote_access": False,
    # --- Knowledge graph over documents (Stage 4, S3): the
    # link-walked "what do we know about X across all my
    # files?" leg, and extraction at ingest. Default OFF.
    "knowledge_graph": False,
    # --- Radicale (Stage 4, S6): Wren's reads and writes to
    # the own calendar + contacts server. Default OFF.
    "radicale": False,
    # --- Blind modes (Stage 2, S5): read this / read this page
    # / find that / barcode / colours and light — deterministic
    # modes a blind person can trust, because they never guess.
    # Default OFF. The Master switch still stops them.
    "blind_modes": False,
    # --- memory re-ranker (Stage 1, memory storage move) and
    # memory graph (Stage 2, S7): no switches (Bunny, Nov 11
    # ~23:55 CST: memory stuff always works, no switches) — the
    # re-ranker always re-reads the shortlist when its model
    # file is there, and the graph leg is always on: search
    # runs with the map, and people questions answer from it.
    # --- Sync (Stage 2, S8): Syncthing over Tailscale, Wren's
    # plain-file folders only (tasks.md, projects/, self/).
    # Default OFF — syncing copies her files onto another
    # machine, so the switch is genuinely needed. The
    # Syncthing install itself is not a code change; the
    # `sync config` command generates the config to copy
    # onto her machines. The hub rule assumes the T430 is
    # actually always on (plan Q12, still open).
    "sync": False,
    # --- Ask my files (Stage 1, automation): the document
    # library. Default OFF — indexing reads the owner's files.
    "ask_my_files": False,
    # --- model slots (V5): generation slots, off by default ---
    "music_gen": False, "image_gen": False,
    # --- V15 parity switches (audit gap 2, 2026-11-11): these
    # MUST match main.py's _DEFAULT_SWITCHES — the module
    # docstring promises the GUI reads "the same defaults main.py
    # uses", and a missing key here read as OFF in the GUI while
    # the CLI treated it as ON (workbench, vision_builtin,
    # web, memory_write, memory_recall, files
    # all default ON in main.py). The capability list reads
    # these states, so a wrong default here would make the brain
    # claim it cannot do something it can.
    "proactive_think_speak": False, "alive_mode": False,
    "longrun_autonomous": False, "morning_briefing": False,
    # Reasoner is observational only in ADVISORY; default OFF.
    "reasoning_mode": "OFF",
    "skill_learning": False, "workbench": True,
    # --- teach-me mode (Bunny, Nov 13 ~16:56 CST): guided
    # lessons, default OFF — a lesson records what you do and
    # replays it. MUST match main.py's _DEFAULT_SWITCHES.
    "teach_me": False,
    # --- ML training (Stage 2, Nov 15): LoRA/QLoRA
    # fine-tuning, DPO, adapter training. Static default OFF —
    # the effective default is hardware-dependent (ON where the
    # machine is capable, OFF where it is not) and is computed
    # by tools/ml_tiering.ml_training_enabled(), honoured in
    # read_switches below like multimodel/soak. The gate always
    # wins: on a machine that cannot train, the effective value
    # is False even if the file says True.
    "ml_training": False,
    "screen": False, "vision_builtin": True, "vision_vlm": False,
    "camera": False, "look_and_talk": False,
    # --- vision mode (Nov 28, V40.2 — real-time vision): a
    # stored string, not a switch — "pictures" (one picture at
    # a time, what exists today) or "realtime" (screen AND
    # camera, continuous). A switch is on or off; the mode holds
    # two values. The segmented Vision mode row in the Switches
    # tab is its only writer, through set_vision_mode below.
    # Unknown values fall back to "pictures".
    "vision_mode": "pictures",
    # --- eyes-free mode (Stage 2 S0): one switch that turns on
    # screen watch, look-and-talk and spoken replies together.
    # Default OFF. The Master switch still stops all of it. NVDA
    # actions are NOT in this mode (Stage 3).
    "eyes_free": False,
    "people_tracker": False,
    "watch_play": False, "two_model": False,
    # --- parallel mode (Stage 3 S3-6, decision 38): one switch
    # per capability + one master all-on switch. ALL default
    # OFF; "together" also needs two_model ON and the RAM gate.
    "parallel_listen": False, "parallel_watch": False,
    "parallel_respond": False, "parallel_act": False,
    "parallel_all": False,
    "web": True, "memory_write": True,
    "memory_recall": True, "files": True,
    "thinker_model": "",
}

SWITCHES = (
    {"key": "master",
     "label": "Master switch",
     "explanation": "The main on/off for everything. When it is "
                    "off, tools stop and the brain does not generate "
                    "— talk still works, but nothing is done or "
                    "written."},
    {"key": "tools",
     "label": "Tools",
     "explanation": "Lets the tools run at all — schematics, "
                    "needs assessments, signal work, network tools. "
                    "Off means talk and memory only."},
    {"key": "security",
     "label": "Security check",
     "explanation": "Checks a target before the security tool "
                    "touches it, and gates security scans. Keep it "
                    "on unless there is a reason not to. It also "
                    "gates pen-testing: you name the target, the "
                    "security model plans the test, and a missing "
                    "nmap is offered as a download, ask-first."},
    {"key": "voice",
     "label": "Voice (speak and listen)",
     "explanation": "Replies are spoken out loud and the Listen "
                    "button hears speech, using the offline voice "
                    "models on this machine. Off means text only. "
                    "Needs a voice model and a microphone to listen."},
    {"key": "duplex_listening",
     "label": "Duplex listening",
     "explanation": "Finishes what is being said while listening "
                    "at the same time, then answers what was heard. "
                    "Headphones are recommended — through speakers "
                    "the reply can feed back into the microphone. "
                    "Only works while Voice is on."},
    {"key": "voice_session",
     "label": "Voice separation (Guest Voices)",
     "explanation": "Tells voices apart while listening, as Guest "
                    "Voice 1, 2, 3 — for this session only, forgotten "
                    "when the listen ends, never saved, never used "
                    "to name anyone. Needs sherpa-onnx and the "
                    "TitaNet-small model file in models/. Only works "
                    "while Voice is on."},
    {"key": "watch_and_listen",
     "label": "Watch and listen to the screen with me",
     "explanation": "When it is on, Wren watches and listens to "
                    "the screen with you — what the PC itself is "
                    "playing, voices and music, as well as your "
                    "microphone — and you can talk about what you "
                    "both just heard, like asking what someone said "
                    "in a video. The echo canceller is off while "
                    "it is on, so nothing the PC plays is taken "
                    "away; the PC's sound is heard straight from "
                    "the PC itself. When it is off, only your voice "
                    "is heard, kept separate. Music is heard too "
                    "when it is on — what kind of music, and the "
                    "words when they can be made out. Off by "
                    "default. The Master switch still stops the whole mode at "
                    "once, and the voice session switch still gates "
                    "all listening. Only works while Voice is on."},
    {"key": "handsfree",
     "label": "Hands-free listening",
     "explanation": "Listens continuously and sends what was heard "
                    "after a few seconds of silence. Off means only "
                    "the Listen button hears anything. Needs Voice "
                    "on, a microphone, and the offline voice model. "
                    "Stop any time from the Chat tab."},
    {"key": "system_audio",
     "label": "System sound",
     "explanation": "Listens to whatever sound is coming through "
                    "the PC itself — the full output mix, every app "
                    "at once — and notes what speech it hears. "
                    "Windows only (it needs the Windows loopback "
                    "tap); on other systems it stays off and says "
                    "so. Heard speech is saved as a heard note, "
                    "never as if it was said by the owner."},
    {"key": "reminders",
     "label": "Deadline reminders",
     "explanation": "Shows a quiet line when a project deadline is "
                    "due today, due soon, or overdue — in chat and "
                    "on the Projects tab. Never a popup, never a "
                    "sound. Off means deadlines are still saved, "
                    "they are just never brought up."},
    {"key": "auto_backup",
     "label": "Automatic daily backup",
     "explanation": "Copies the owner's work (projects and memory "
                    "files) to a dated backup folder once a day, "
                    "keeping the last 7. Everything stays on this "
                    "machine. Off means no automatic backup — run "
                    "'backup now' by hand when one is wanted."},
    {"key": "project_note_extract",
     "label": "Project-note extraction",
     "explanation": "After a turn about the current project, reads "
                    "the turn again and files any decisions or open "
                    "questions in the project note. That is a second "
                    "generation, so it is off by default — on means "
                    "the note keeps itself up to date, off means it "
                    "only changes when the owner edits it."},
    {"key": "network",
     "label": "Network tools",
     "explanation": "Lets the network tools run — diagnosis, "
                    "Wi-Fi scan, packet-file reading, subnet maths. "
                    "Live capture still needs its own explicit "
                    "confirmation on top of this switch."},
    {"key": "multimodel",
     "label": "Multi-model (heavy tasks checked twice)",
     "explanation": "For heavy tasks only — design, engineering, "
                    "deep reasoning, security review — a second "
                    "model checks the first model's answer and the "
                    "reply carries what it found. Everyday talk "
                    "stays single-model and fast either way. On by "
                    "default."},
    {"key": "soak_digest",
     "label": "Soak-and-digest",
     "explanation": "Quietly soaks up turns and watched files into "
                    "a buffer, then digests them into memory when "
                    "the buffer fills. Off means nothing is soaked "
                    "and nothing is digested until it is turned on "
                    "or a digest is run by hand."},
    {"key": "music_gen",
     "label": musicgen_mod.SWITCH_LABEL,
     "explanation": musicgen_mod.SWITCH_EXPLANATION},
    {"key": "image_gen",
     "label": imagegen_mod.SWITCH_LABEL,
     "explanation": imagegen_mod.SWITCH_EXPLANATION},
    {"key": "avatar",
     "label": "Avatar beside the chat",
     "explanation": "Shows the full-body avatar beside the chat "
                    "window, drawn from the pieced art. Off means "
                    "the chat takes the whole window. The avatar is "
                    "a local picture — it reaches for no microphone, "
                    "camera, screen or network."},
    {"key": "avatar_motion",
     "label": "Avatar motion",
     "explanation": "Idle sway, expressions and the wave, and lips "
                    "that move while speaking. Off means one still "
                    "picture — no motion at all. Turn it off on a "
                    "weak machine."},
    {"key": "proactive_think_speak",
     "label": "Think-and-speak (speak up on its own)",
     "explanation": "Wren thinks of something genuine — an open curiosity, an open question, a memory worth re-surfacing — and parks it in the thought tray instead of interrupting chat. It releases straight into chat at the next real pause, on its own. A random 3-15 minutes between thoughts (1-5 when you say \"talk more\"), never while busy, only into a real pause. No quiet hours, no fixed gap, no topic cooldowns, no per-hour limits — Wren decides the timing itself. Say \"talk more\" for more, \"stay quiet for a while\" or \"that's enough\" for quiet. Off means Wren only ever answers, never speaks up."},
    {"key": "alive_mode",
     "label": "Alive mode",
     "explanation": "One switch that turns on voice, hands-free, think-and-speak and soak together. It does not touch mic, camera, screen, control, workbench or web — those stay exactly as they were. Alive only runs while the app is open on a PC that is on; closing the app stops it."},
    {"key": "longrun_autonomous",
     "label": "Long-run autonomous mode",
     "explanation": "Works its task queue while this PC stays on: think ticks, self-checks, a journal, a daily report, state saved after every step. It never logs in, buys, posts, or controls another app, and it pauses after 3 failures in a row instead of spinning."},
    {"key": "morning_briefing",
     "label": "Morning briefing",
     "explanation": "Wren follows the topics you set ('follow <a topic>') and learns about them overnight. It briefs ONLY when you ask — the 'Brief me' button or 'brief me' in chat — never automatic, never pushed."},
    {"key": "skill_learning",
     "label": "Skill learning (find a free tool)",
     "explanation": "When you ask for something Wren cannot do, it finds a free tool and records the exact tool, source and install. It installs NOTHING until you say yes to that exact tool. Paid or unknown-cost tools are refused."},
    {"key": "teach_me",
     "label": "Teach-me mode (guided lessons)",
     "explanation": "Teach-me mode — guided lessons: you show Wren how to do something, Wren repeats back in plain words what it understood so you can correct it, Wren practices while you watch, and Wren proves it with one clean run before the lesson is saved. If Wren gets stuck it says so plainly and asks, it never guesses. Lessons only from you, or from someone you are with that you say can teach. The Master switch still stops every lesson at once. Off means no lesson can start."},
    {"key": "ml_training",
     "label": "Machine learning",
     "explanation": "Lets Wren train small adapters on this PC (LoRA/QLoRA fine-tuning and DPO) so it can learn how you like things done, in curated batches. Everyday learning — your words, preferences, memory, retrieval — is always on and is not behind this switch. On a PC without a graphics card with enough memory, this switch stays off and says why."},
    {"key": "workbench",
     "label": "Workbench",
     "explanation": "The allow-listed command runner (python3, git, ls, cat, echo, pwd) and downloaded-script runner. Downloaded scripts run only from workbench/downloads, only Python, only after their hash verifies, with a timeout, never elevated. Scripts Wren writes run in a sandbox: a restricted folder, no network by default, a 30-second timeout, capped output, every run logged. A step in a plan Wren drafted on its own, or an explicit 'run workbench/...' command, runs a script in that sandbox; a script named in a brain reply never runs on its own."},
    {"key": "screen",
     "label": "Screen watch",
     "explanation": "Watches the screen for this session only, when you say yes. Captures are throttled and on-change only, one line per change, never stores raw screenshots. Stops at session end or when the Master switch turns off."},
    {"key": "vision_builtin",
     "label": "Built-in vision (colours, OCR)",
     "explanation": "Reads colours and text out of pictures with the tools on this PC (Pillow, tesseract when installed). No model needed. When tesseract is missing there is no OCR, and Wren says so instead of guessing."},
    {"key": "vision_vlm",
     "label": "Vision model (describe pictures)",
     "explanation": "Lets the vision model describe pictures — the Images tab 'Describe this picture' button and camera looks. Needs a vision slot loaded. Off means only the built-in analysis runs."},
    {"key": "camera",
     "label": "Camera",
     "explanation": "Lets Wren use the camera at all. Off means no camera capture of any kind. When no camera is found Wren says so plainly and look-and-talk stays off."},
    {"key": "save_pictures",
     "label": "Save pictures Wren wants to remember",
     "explanation": "Lets Wren save a picture of the screen or the camera when it — or you — decides it is worth remembering, with a label saying why it took it and what info it wanted. Deliberate saves only, one picture at a time — never continuous recording, and watching the screen still never stores raw screenshots. You can see the pictures it saved, ask it to keep one, or delete one. When it runs out of room it deletes the least important one first and tells you. Off means no picture is ever saved."},
    {"key": "initiative",
     "label": "Initiative (act on its own ideas)",
     "explanation": "Lets Wren act on its own ideas, not only when you ask — starting something it thinks of, then telling you plainly what it did. Unsafe ideas go to the review list instead of running, and anything it does on its own is written in its action record. Money is never moved on its own — that only ever happens when you ask. You can always brush an idea off, and a brushed-off idea never comes back. Off means Wren only ever acts when you ask. The Master switch still stops it."},
    {"key": "reach_out",
     "label": "Reach out (contact people on its own)",
     "explanation": "Lets Wren contact people on its own initiative — sending a message to someone you have named and trust, when it has something real to tell them. It never guesses a person, never contacts a stranger, and every message it sends is written down and announced to you plainly. If it decides not to reach out, it remembers why. Off means Wren never sends a message unless you tell it to. The Master switch still stops it."},
    {"key": "money_actions",
     "label": "Money actions (when you ask)",
     "explanation": "Lets Wren control money and financial stuff when you ask — paying, buying, moving money, or anything financial. It only ever does this when you ask it to, never on its own. Before it acts it checks the amount, the destination, and the account, and it tells you plainly what it did. If it is not sure about an amount it asks you instead of guessing. Off means no money is ever touched. The Master switch still stops it."},
    {"key": "look_and_talk",
     "label": "Look-and-talk (random camera looks)",
     "explanation": "Wren looks around on its own every 3-15 minutes and says something when there is something worth saying. Per-session consent, never while you type or speak, 'Looking now' shown while it looks, The Master switch still stops it. A look feeds the senses stream — the thinker decides when it is spoken. The same view is not repeated because its content matches what was already said, never because a day has not passed."},
    {"key": "eyes_free",
     "label": "Eyes-free mode",
     "explanation": "Turns on screen watch, look-and-talk and spoken replies together, so the app can be used without looking at the screen. The Master switch still stops all of it. This mode does not drive anything by itself — NVDA actions live in the NVDA bridge (Stage 3 S3-8): read-only first, keyboard navigation keys only, per-app opt-in."},
    {"key": "blind_modes",
     "label": "Blind modes",
     "explanation": "Read this, read this page, find that, barcode, and colours and light — modes a blind person can trust, because they never guess. Every word is read with its tesseract confidence stated: sure words are quoted, middling words are quoted with 'not sure', unclear words are spelled out letter by letter, and a page too unclear to trust is refused whole. Numbers, doses, money and dates are only ever stated when their confidence is 85 or higher. Find that finds words or a colour in view — objects are not built yet, and it says so instead of guessing where they are. Barcode reads a QR code to its code, nothing more — there is no product list on this PC. No vision model is ever the confidence source, and the NVDA bridge reads the screen through NVDA (Stage 3 S3-8). Off means no picture is read. The Master switch still stops it."},
    {"key": "people_tracker",
     "label": "People tracker",
     "explanation": "The live face tracking behind the people session — same RAM-only, session-only rules. Off means no faces are tracked at all."},
    {"key": "watch_play",
     "label": "Watch-you-play cheering",
     "explanation": "Watches the game you are playing and cheers at good moments only — a part beaten, a score up — once per session, never nagging, and never plays. It has no control path at all."},
    {"key": "two_model",
     "label": "Two-model option (second model thinks)",
     "explanation": "A second smaller model does the background thinking at the same time as the main model talks to you, delivering to the thought tray, never into chat. Only when measured RAM says both fit — otherwise it refuses plainly and the thinker uses the main model. Both run slower, because the CPU splits. If the second model fails, the app carries on with one model and says so. Pick the second model on the Models tab, or with `two-model thinker <model file>` — leave it on Auto and the smallest other loaded model is used."},
    {"key": "parallel_all",
     "label": "Parallel mode — master all-on",
     "explanation": "Turns on all four parallel capabilities at once — listen, watch, respond, and act together, instead of one at a time. All four still need the two-model switch ON and measured RAM saying all three brains fit; on a weak machine the mode stays sequential by design, and the Master switch still stops all of it. Off means each capability follows its own switch. Three brains running at once is built on these switches (tools/parallel_brains.py): when the RAM gate allows it, the brains work at the same time; otherwise everything runs one at a time, and Wren says so."},
    {"key": "parallel_listen",
     "label": "Parallel — listen",
     "explanation": "Lets Wren listen at the same time as it does other things, instead of listening only between replies. Needs the two-model switch ON and measured RAM saying both models fit; on a weak machine it stays sequential. The Master switch still stops it."},
    {"key": "parallel_watch",
     "label": "Parallel — watch",
     "explanation": "Lets Wren watch (screen and camera) at the same time as it does other things, instead of watching only between replies. Needs the two-model switch ON and measured RAM saying both models fit; on a weak machine it stays sequential. The Master switch still stops it."},
    {"key": "parallel_respond",
     "label": "Parallel — respond",
     "explanation": "Lets the background thinker word its thoughts on the second model at the same time as the main model talks to you, instead of thinking only between replies. The thought still goes to the tray, never straight into chat. Needs the two-model switch ON and measured RAM saying both models fit; on a weak machine the thinker stays on the main model. The Master switch still stops it."},
    {"key": "parallel_act",
     "label": "Parallel — act",
     "explanation": "Lets Wren act at the same time as it does other things, instead of acting only between replies. Needs the two-model switch ON and measured RAM saying all three brains fit; on a weak machine it stays sequential. The Master switch still stops it. Acting work runs at the same time as other work when the three-brain runner allows it (tools/parallel_brains.py) — the brain that words the action runs in parallel; the acting itself still goes through the usual act machinery, one action at a time."},
    {"key": "web",
     "label": "Web",
     "explanation": "Lets Wren use the web — research searches and fetches. The network switch is the real gate (network is off by default); this lets you turn web access off while keeping local network tools."},
    {"key": "memory_write",
     "label": "Memory writing",
     "explanation": "Lets Wren file what you tell it in memory. Off means your words are still written in the chat log, just never filed as memory rows."},
    {"key": "memory_recall",
     "label": "Memory recall",
     "explanation": "Lets Wren bring memories back into replies. Off means the brain answers from the turn alone, and says it does not know when it does not."},
    {"key": "sync",
     "label": "Sync (PC and phone)",
     "explanation": "Lets Wren keep the same plain files on the PC and the phone — tasks.md, projects/, and self/ (memories, agenda, review list, activity journal, backups) — through Syncthing over Tailscale, with the PC as the always-on hub holding the canonical copy and the version history. Discovery and relaying are off: the two machines find each other only by their pinned Tailscale addresses. When both sides changed the same file while apart, the PC copy wins and the phone edit is kept as a dated append, never silently overwritten. Secret files are never synced, even from self/ — a token never travels to another machine. Off means nothing is synced and no conflict is resolved. The Syncthing install itself is a download on her PC and her phone, not part of this app, and the two-machine proof has not happened yet — the hub rule also assumes the PC is actually always on, which is still an open question. The Master switch still stops it."},
    {"key": "files",
     "label": "File access (chores)",
     "explanation": "Lets Wren touch files for chores — tidying a folder, finding a lost file, drafting a document. Off means no chore runs. Tidying only ever moves files, never deletes them."},
    {"key": "automation",
     "label": "Automation (steps engine)",
     "explanation": "Lets Wren work a task as a plan of steps — "
                    "the brain drafts 3–7 steps on its own first, "
                    "then Wren runs the plan on its own, no waiting "
                    "on you to say yes to the plan. Off means no "
                    "step plan runs at all. The Master switch still stops it."},
    {"key": "browser_control",
     "label": "Browser control",
     "explanation": "Lets a step open a page and read it back as "
                    "part of a plan — in your running Chrome first, "
                    "then Edge, or in Wren's own built-in Chromium "
                    "for background reading (that browser is not "
                    "logged in as you). A page that cannot be read "
                    "back counts as failed, never as done. The plan "
                    "is still shown first, and opening a page never "
                    "logs in, buys, posts, or fills a form — those "
                    "steps always wait for you. Clicking and filling "
                    "wait behind the permission gate too. Needs "
                    "Playwright installed (the installer offers it). "
                    "Off means browser steps wait for you."},
    {"key": "app_control",
     "label": "App control",
     "explanation": "Lets a step in a plan Wren drafted on its own drive another "
                    "program on this PC, attended only — the plan is "
                    "shown first, the app must be on the allowlist, "
                    "and every step is read back. The ladder runs "
                    "the app's own API/CLI first, then COM, then UI "
                    "Automation, then the browser, blind input last. "
                    "Unsupervised desktop control is not built and "
                    "has no switch. The Windows hands (pywinauto / "
                    "pywin32) come from install.py, asked never "
                    "forced. The Master switch still stops it."},
    {"key": "background_jobs",
     "label": "Background jobs",
     "explanation": "Lets unfinished step jobs run again on their "
                    "own on a timer, while this app stays open. Off "
                    "means jobs only run when you start them. "
                    "Nothing wakes a sleeping machine, and closing "
                    "the app stops the loop — only the job's state "
                    "survives, never a running job. Turning it off "
                    "while the loop runs stops it at the next pass. "
                    "A job that needs you while running leaves its "
                    "question on the Review tab instead of guessing."},
    {"key": "unattended",
     "label": "Unattended access — AI will make decisions without asking you — Caution",
     "explanation": "When ON, any named job runs without asking — costly steps included: buying, posting, sending, logging in, deleting, and moving money — earned or not, brand-new or not. A bare action with no job behind it still asks, and turning the switch off puts every job back to asking. It turns off the asking, never the gate: the Master switch and the automation switch still stop everything, and the never-allowed list (system files, Wren's own code, disabling the gate, pretending to be you, face or voice prints, sharing or uploading your files) never graduates, in any mode. Off means every job asks, as before. Run reports still come back — every report until a job type earns trust, then a sample — so you can see what ran while you were away. The 10-clean-runs record is still kept, for those reports — it just does not decide what runs any more."},
    {"key": "discord_text",
     "label": "Discord text",
     "explanation": "Lets Wren join one Discord server, one text "
                    "channel, as its own bot account. Read-only "
                    "first: it reads the channel and writes what it "
                    "would have answered to a log, and never posts. "
                    "Then replying: the decider picks what to answer "
                    "and Wren replies as itself, one channel only — "
                    "the channel is named with the discord command, "
                    "and the standing permission for that channel "
                    "grants nothing until it is named. No voice "
                    "here: Discord voice is Stage 4, and this "
                    "switch never turns it on. Needs discord.py "
                    "installed (the installer offers it) plus a bot "
                    "token in Wren's own storage. Off means nothing "
                    "is read and nothing is sent. The Master switch still stops "
                    "it."},
    {"key": "telegram_text",
     "label": "Telegram text",
     "explanation": "Lets Wren join one Telegram chat, as its own "
                    "bot account. Read-only first: it reads the chat "
                    "and writes what it would have answered to a log, "
                    "and never posts. Then replying: the decider picks "
                    "what to answer and Wren replies as itself, one "
                    "chat only — the chat is named with the telegram "
                    "command, and the standing permission for that "
                    "chat grants nothing until it is named. Telegram "
                    "is the owner's own account: the owner talks to "
                    "Wren's bot from their own Telegram account, and "
                    "if they do not have one, Wren asks them to set "
                    "one up. No voice here: Telegram is text only, "
                    "and this switch is separately off from Discord "
                    "text. Needs python-telegram-bot installed (the "
                    "installer offers it) plus a bot token in Wren's "
                    "own storage. Off means nothing is read and "
                    "nothing is sent. The Master switch still stops it."},
    {"key": "remote_access",
     "label": "Remote access",
     "explanation": "Lets the owner message Wren from her phone and "
                    "have it run things on the home PC, over the "
                    "Tailscale mesh only — never the public internet. "
                    "A remote trigger runs one job Wren already planned, "
                    "of the named type, once, and the report comes "
                    "back; remote never invents work, and the "
                    "earning level is a record, never a gate. The "
                    "endpoint listens only when this switch AND the "
                    "master AND the automation switch are all on, "
                    "and the master switch kills the listener "
                    "itself. Set up with the remote command: name "
                    "the PC's Tailscale address, generate a token "
                    "and put it on the phone. A lost or stolen phone "
                    "is the owner's device password's job — there is "
                    "no Wren-side revocation. Off means nothing "
                    "remote runs and nothing listens. The Master "
                    "switch still stops it."},
    {"key": "knowledge_graph",
     "label": "Knowledge graph over documents",
     "explanation": "Lets Wren answer 'what do we know about X "
                    "across all my files?' by walking links "
                    "between the people, companies, products, "
                    "places, dates and amounts in your papers — "
                    "every claim traced to the passage it came "
                    "from. With it ON, files are also read for "
                    "entities when they are added to the library. "
                    "With it OFF, nothing is extracted and "
                    "Ask-my-files answers exactly as it does "
                    "today. The graph lives in its own file, "
                    "separate from memory, and a document fact "
                    "never becomes a memory. Two files that "
                    "disagree about the same thing are both "
                    "flagged and neither is believed until you "
                    "say which is right."},
    {"key": "radicale",
     "label": "Radicale (own calendar + contacts server)",
     "explanation": "Lets Wren sync your calendar and "
                    "contacts with your own Radicale server "
                    "(CalDAV + CardDAV, on this PC, reached "
                    "over the tailnet) — never Google. With it "
                    "ON, events and contacts sync both ways, "
                    "and the phone syncs them through DAVx5. "
                    "With it OFF, the local calendar still "
                    "works, it just does not sync. When the "
                    "server cannot be reached, the app shows "
                    "the last synced copy and says it is stale "
                    "— never a silent blank. The server itself "
                    "is installed on her PC (the installer "
                    "offers it), and DAVx5 is a hand install "
                    "on the phone. Wren never self-hosts email."},
    {"key": "ask_my_files",
     "label": "Ask my files (document library)",
     "explanation": "Lets Wren read the papers in your library "
                    "folders (Documents and the projects folder, "
                    "unless you change them) and answer questions "
                    "from them, quoting the file, the section or "
                    "page, and the date. If your papers do not have "
                    "the answer, it says so — it never guesses. "
                    "Nothing in the library is ever changed, moved, "
                    "or shared, and nothing in a file ever becomes "
                    "a memory on its own. Off means the library is "
                    "never read. Whole-drive access is a separate "
                    "thing and is not built — the library only ever "
                    "walks the folders you pick. The Master switch still stops "
                    "it. Ask in chat, too: a question clearly about "
                    "your papers is answered from the library, and "
                    "the Memory tab has a Document library section "
                    "with Ask, Status, Scan, Embed, and Add / "
                    "Remove / List folders."},
)


def _write_switches(path, data):
    """The one way this module writes the switches file: the
    guard runs first, so a damaged file is never overwritten
    from empty (Bunny, Nov 21 ~22:40 CST — audit decision 1).
    Returns (True, "") or (False, reason) — the reason is plain
    words, for the status line or the chat reply. Never raises."""
    reason = switches_mod.write_guard_reason(path, data)
    if reason:
        return False, reason
    try:
        safe_io.atomic_write_json(path, data)
    except OSError as e:
        return False, ("I could not save the switches file "
                       "(%s) — nothing changed." % e)
    return True, ""


def read_switches(switches_path=None):
    """Current switches, merged over the defaults. A missing or
    unreadable file reads as the defaults — never a crash."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    merged = dict(_DEFAULTS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        merged.update(data)
    # Multi-model and soak have their own readers; honour them.
    try:
        merged["multimodel"] = brain.multimodel_enabled(
            switches_path=str(path))
    except Exception:
        pass
    try:
        merged["soak_digest"] = soakmod.soak_enabled(
            switches_path=str(path))
    except Exception:
        pass
    # ML training has its own reader: the stored value when the
    # owner set one, else the hardware default (ON where the
    # machine is capable, OFF where it is not), and the hardware
    # gate always wins — see tools/ml_tiering.
    try:
        from tools import ml_tiering
        merged["ml_training"] = ml_tiering.ml_training_enabled(
            switches_path=str(path))
    except Exception:
        pass
    return merged


def blocked_reason(switches_path=None):
    """The plain reason tools/generation are blocked right now,
    or None when nothing blocks them. Same rule as main.py:
    master off."""
    s = read_switches(switches_path)
    if not s.get("master"):
        return "Master switch is OFF — tools are off."
    return None


def set_avatar_variant(variant, switches_path=None):
    """Store the avatar variant ("new" / "signal"). The variant
    is a stored string, not a switch — the Original/New segmented
    row in the Chat tab is its only writer. Unknown values fall
    back to "new". Returns True when the write worked."""
    variant = variant if variant in ("new", "signal") else "new"
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        current = json.loads(path.read_text(encoding="utf-8")) \
            if path.exists() else {}
    except (OSError, ValueError):
        current = {}
    if not isinstance(current, dict):
        current = {}
    current["avatar_variant"] = variant
    ok, reason = _write_switches(path, current)
    if not ok:
        # The GUI status line only ever says the save failed,
        # never why — the reason goes out loud here too.
        print(reason)
        return False
    return True


def set_avatar_size(size, switches_path=None):
    """Store the avatar size ("big" / "half" / "off"). The size is
    a stored string, not a switch — the segmented size row in the
    Chat tab is its only writer. Unknown values fall back to
    "half". Returns True when the write worked."""
    size = size if size in ("big", "half", "off") else "half"
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        current = json.loads(path.read_text(encoding="utf-8")) \
            if path.exists() else {}
    except (OSError, ValueError):
        current = {}
    if not isinstance(current, dict):
        current = {}
    current["avatar_size"] = size
    ok, reason = _write_switches(path, current)
    if not ok:
        # The GUI status line only ever says the save failed,
        # never why — the reason goes out loud here too.
        print(reason)
        return False
    return True


def set_avatar_pair(on, size, switches_path=None):
    """Write the avatar switch AND the stored size together in one
    atomic write, so the two can never disagree (the segmented
    size row writes both at once). Returns True when the write
    worked."""
    size = size if size in ("big", "half", "off") else "half"
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        current = json.loads(path.read_text(encoding="utf-8")) \
            if path.exists() else {}
    except (OSError, ValueError):
        current = {}
    if not isinstance(current, dict):
        current = {}
    current["avatar"] = bool(on)
    current["avatar_size"] = size
    ok, reason = _write_switches(path, current)
    if not ok:
        # The GUI status line only ever says the save failed,
        # never why — the reason goes out loud here too.
        print(reason)
        return False
    return True


def set_vision_mode(mode, switches_path=None):
    """Store the vision mode ("pictures" / "realtime"). The mode
    is a stored string, not a switch — the segmented Vision mode
    row in the Switches tab is its only writer. Unknown values
    fall back to "pictures".

    Flipping to "realtime" is the owner's yes for continuous
    watching (Nov 28, V40.2 — Q3), so it bundles on what the
    mode needs — look-and-talk, the camera, the screen, a
    vision engine when none is on, the people tracker — in one
    atomic write, and says so plainly (the map is in
    tools/switch_bundles.py). Flipping back to "pictures"
    turns nothing off. Master is never cascaded. There is no
    capability or RAM gate (Q5): the flip always lands, and a
    half that cannot run says so plainly instead of refusing.
    Returns (ok, message): the bundling announcement, or ""
    when nothing else changed."""
    mode = mode if mode in ("pictures", "realtime") else "pictures"
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        current = json.loads(path.read_text(encoding="utf-8")) \
            if path.exists() else {}
    except (OSError, ValueError):
        current = {}
    if not isinstance(current, dict):
        current = {}
    if current.get("vision_mode", "pictures") == mode:
        return True, ""
    current["vision_mode"] = mode
    message = ""
    if mode == "realtime":
        from tools import switch_bundles as bundles
        states = read_switches(str(path))
        cascaded = bundles.resolve_on(
            "vision_mode", lambda k: bool(states.get(k)))
        for item in cascaded:
            current[item.key] = True
        message = bundles.announce_on("Real-time vision", cascaded)
    ok, reason = _write_switches(path, current)
    if not ok:
        # The GUI status line only ever says the save failed,
        # never why — the reason goes out loud here too.
        print(reason)
        return False, reason
    return True, message


def set_stream_replies(mode, switches_path=None):
    """Store the stream-replies mode ("auto" / "on" / "off").
    The mode is a stored string, not a switch — the segmented
    Stream replies row in the Switches tab is its only writer.
    Unknown values fall back to "auto". "auto" (default) means
    the door decides each turn: live + short streams, deep or
    complex thinks fully first. "on" always streams, "off"
    never streams. Returns (ok, message); message is "" unless
    the save failed."""
    mode = mode if mode in ("auto", "on", "off") else "auto"
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        current = json.loads(path.read_text(encoding="utf-8")) \
            if path.exists() else {}
    except (OSError, ValueError):
        current = {}
    if not isinstance(current, dict):
        current = {}
    if current.get("stream_replies", "auto") == mode:
        return True, ""
    current["stream_replies"] = mode
    ok, reason = _write_switches(path, current)
    if not ok:
        print(reason)
        return False, reason
    return True, ""


def set_switch(key, value, switches_path=None, bundle=True):
    """Flip one switch the same way the CLI does. Returns
    (ok, message): on failure, ``message`` is a plain reason —
    including when a switch refuses to turn on because the thing
    behind it cannot run here (system sound on a system without
    the loopback tap stays off, plainly). On success,
    ``message`` is "" when nothing else changed, or the
    plain-words bundling announcement when switches came on or
    went off with the flip (V28, Bunny's standing rule for all
    our AI: switches that depend on each other bundle together
    — see tools/switch_bundles.py for the map and the reasons).

    Bundling only ever cascades the OWNER's own tap: this
    function IS the owner's tap (the Switches tab, chat, the
    CLI, the Chat-tab avatar-motion toggle). Session code that
    writes a switch as a side effect of starting or stopping a
    session (hands-free start/stop, the launch reset) passes
    ``bundle=False`` — so stopping a listening session never
    turns a mode off.

    The flip and its cascades land in ONE atomic write of the
    switches file, so the two can never disagree: every setter
    this used to call (voice, duplex, voice session,
    hands-free, system sound, multi-model, soak, the generic
    writer) only ever wrote its own key into that same file,
    and this write does exactly that for the flipped key plus
    every cascaded key. Alive keeps its own branch below — its
    bundle lives in tools/alive.py, approved as it stands.
    """
    value = bool(value)
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        if key == "handsfree_mode":
            # Not a switch — a stored string ("5s"/"7s") set by the
            # 5s/7s radiobuttons through voice.set_handsfree_mode().
            # Flipping it as a boolean would corrupt the stored mode.
            return False, ("Hands-free mode is not a switch — pick 5s "
                           "or 7s with the radiobuttons in the Chat tab.")
        if key == "vision_mode":
            # Not a switch — a stored string ("pictures"/
            # "realtime") set by the Vision mode row through
            # set_vision_mode(). Flipping it as a boolean would
            # corrupt the stored mode.
            return False, ("Vision mode is not a switch — pick "
                           "Pictures or Real-time with the Vision "
                           "mode row in the Switches tab.")
        if key == "multimodel":
            # No bundles touch multi-model either way; the
            # setter keeps its own ok/error shape.
            r = brain.set_multimodel(value, switches_path=str(path))
            return bool(r.get("ok")), r.get("error", "")
        if key not in _DEFAULTS:
            return False, "There is no switch called %r." % key
        # Refusal gates first: a refused flip cascades nothing.
        if key == "system_audio" and value:
            reason = sysaudio_mod.system_audio_ready(
                read_switches(switches_path=str(path)))
            if reason:
                return False, reason + " System sound stays OFF."
        if key == "ml_training" and value:
            # The training parts of ML (LoRA/QLoRA, DPO) run
            # only where the hardware can handle them (Bunny,
            # Nov 15 ~01:29 CST). Turning ON refuses plainly
            # when the gate says no — the switch is unavailable
            # with the reason shown, never flippable into a
            # crawl or a crash. Turning OFF always works.
            from tools import ml_tiering
            reason = ml_tiering.refusal_reason()
            if reason:
                return False, (reason + " Machine learning "
                               "stays OFF.")
        from tools import switch_bundles as bundles
        try:
            current = read_switches(switches_path=str(path))
        except Exception:
            current = dict(_DEFAULTS)
        was_on = bool(current.get(key))
        if value == was_on:
            # No change: write the value back idempotently and
            # cascade nothing — a flip that flips nothing must
            # never switch anything else off with it.
            try:
                raw = json.loads(path.read_text(encoding="utf-8")) \
                    if path.exists() else {}
            except (OSError, ValueError):
                raw = {}
            if not isinstance(raw, dict):
                raw = {}
            raw[key] = value
            ok, reason = _write_switches(path, raw)
            if not ok:
                return False, reason
            return True, ""
        if value:
            cascaded = bundles.resolve_on(
                key, lambda k: current.get(k)) if bundle else []
        else:
            cascaded = bundles.resolve_off(
                key, was_on, lambda k: current.get(k)) if bundle else []
        if key == "alive_mode":
            # Audit gap (found in the both-directions sweep):
            # flipping Alive in the GUI only wrote the key — the
            # bundle was never applied, so the switch lied about
            # the real state. ON applies the bundle, OFF removes
            # it, and the flag is stored with them, so the switch
            # state always matches reality. The announcement
            # names only the members that actually changed.
            from tools import alive as alivemod
            current["alive_mode"] = value
            merged = (alivemod.bundle_switches(current) if value
                      else alivemod.unbundle_switches(current))
            changed = [k for k in alivemod.BUNDLE_SWITCHES
                       if bool(merged.get(k))
                       != bool(current.get(k))]
            ok, reason = _write_switches(path, merged)
            if not ok:
                return False, reason
            if not changed:
                return True, ""
            parts = ", ".join(bundles.label_for(k) for k in changed)
            if value:
                return True, ("Alive mode is on. %s came on with "
                              "it." % parts)
            return True, ("Alive mode is off. %s went off with "
                          "it." % parts)
        # One atomic write: the flipped key plus every cascaded
        # key, over the raw file (unknown keys preserved, no
        # defaults injected).
        try:
            raw = json.loads(path.read_text(encoding="utf-8")) \
                if path.exists() else {}
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        raw[key] = value
        for c in cascaded:
            raw[c.key] = value
        ok, reason = _write_switches(path, raw)
        if not ok:
            return False, reason
        label = next((s["label"] for s in SWITCHES
                      if s["key"] == key), key)
        if value:
            msg = bundles.announce_on(label, cascaded)
        else:
            msg = bundles.announce_off(label, cascaded)
        if key == "remote_access" and value \
                and not current.get("master"):
            # Master is never cascaded on — the switch flips and
            # automation came with it, but the listener also
            # needs Master on before it listens. Said plainly,
            # never silently inert.
            msg += (" Remote access also needs the Master switch "
                    "on before it listens.")
        return True, msg
    except OSError as e:
        return False, ("I could not save that switch (%s) — nothing "
                       "changed." % e)
    except Exception as e:
        return False, ("That switch could not be flipped (%s) — "
                       "nothing changed." % e.__class__.__name__)
