"""Feature help (V37, Nov 20, 2026) — the combined fix Bunny ordered.

Bunny, ~04:52: combine BOTH approaches for "Teach me how to
use the Tasks screen" — (a) a feature-help door that catches
these questions, and (b) the brain explaining it in its own
words. Bunny, ~04:54: that combined pattern is the way it
should be for EVERYTHING, not just the Tasks screen — so this
door covers every feature whose real steps can be verified
from the code, not just Tasks.

The problem (measured by the V37 routing battery, Nov 20):
"Teach me how to use the Tasks screen" shortlists day 0.64
(ground 0.417, workbench 0.244), so a decision brain picking
the top action would RUN the day's tasks instead of explaining
how the Tasks screen works — doing stuff instead of teaching.
The deterministic day door does NOT claim it
(``paraphrase.canonical_day_intent`` returns None for both
"Teach me how to use the Tasks screen" and "how do I use the
Tasks screen"), but the do-channel shortlist does, so without
this door the turn reaches the decision brain with "day" on
top. Two more of the same class were found while placing this
door: "how do I back up" is claimed by the backup door, which
RUNS a backup (it wrote a backup file for a question), and
"how do I make music" is claimed by the music door, which
refuses for a switched-off action the owner never asked to
run. So this door sits BEFORE the backup door in both chat
chains (gui/chat.py, main.py) — before backup, music, and the
day door — and the do-channel shortlist gains a gate for help
questions, so no action door can steal one even from another
front-end.

How it works — door finds it, brain explains it:

- ``match_feature_help(text)`` detects a "how do I use X" /
  "teach me how to use X" / "show me how to use X" / "how
  does X work" question about a feature this door knows. The
  framing alone never matches: a feature name must be present
  too, so "how to cook eggs", "how do I change a tire" and
  "what is the capital of France" fall through untouched.
  A run-the-tasks ask ("run my tasks for today", "what's on
  my list today", "handle my work for the day") has no help
  framing and never matches — the day action is untouched.
- ``handle_chat_turn`` gathers the TRUE facts/steps for that
  feature (condensed from the shipped Guide text in
  gui/guide_text.py — the real steps, never invented) and
  hands them to ``reasoned.explain``: the brain explains them
  in its own words, fresh every time, with a fact check
  (must_mention) and one firmer try. No canned reply, no
  rotating templates. When no brain is loaded, the plain help
  text (the steps, in plain words) is the fallback — the
  last resort, exactly as reasoned.py designs it.
- A feature whose steps cannot be verified from the code is
  LEFT OUT of this door (never invented). Not covered:
  the Room / Live tab, models / brain slots, making videos
  (not in this build), the agenda, translation, and the
  pantry stock list. Those fall through to the brain, which
  answers from its capability knowledge.

Never raises. After a match the turn always gets a reply
(reasoned or fallback) — it never falls through to the day
door or the do-channel.
"""

import re

try:
    from tools import phrase_match as _pm
except Exception:  # pragma: no cover - import-time safety
    _pm = None

# The question framing. Broad on purpose — the feature name
# is the real gate, so "how to cook eggs" and "what is the
# capital of France" never match (no feature name in them).
_HELP_FRAMING_RE = re.compile(
    r"\b(teach me how to|show me how to|explain how to|"
    r"how do i|how do you|how can i|how should i|how would i|"
    r"how to use|how to|what is the|what is|what are|"
    r"where is|where do i find|how does|how do)\b")

# A contents question, not a help question: "What is on my
# task list?" asks what is IN the list, not how the Tasks
# screen works — the framing ("what is") and a feature name
# ("task list") are both in it, so without this the door
# answers it with how-to steps instead of the list (Phase 2
# live test, Nov 21). Contents questions fall through to the
# recall doors; how-to questions still match.
_CONTENTS_RE = re.compile(
    r"\bwhat(?:'s| is| are) (?:on|in) (?:my|the)\b")

# Feature names, in check order. Multi-word names first
# within each feature. Switches go LAST: "switch" is a
# generic word that shows up inside other questions ("how do
# I turn the voice switch on" is a voice question, "how do I
# switch the avatar" is an avatar question). Memory goes
# before tasks so "how do I set a reminder for a task" lands
# on reminders. Files go before research so "how do I
# research my files" lands on ask-my-files. Bare "file"
# (singular) is deliberately NOT a files name: "how do I add
# a file to a project" is a project question, and "how do I
# read a file" falls through to the brain.
_FEATURE_RES = (
    ("memory", re.compile(
        r"\b(memory tab|voice notes|reminders|reminder|memory)\b")),
    ("tasks", re.compile(
        r"\b(tasks screen|tasks box|tasks tab|task list|"
        r"tasks\.md|projects tab|project tasks|my tasks|tasks|"
        r"task|projects|project|routines|routine)\b")),
    ("avatar", re.compile(r"\bavatar\b")),
    ("pictures", re.compile(
        r"\b(image generation|make pictures|pictures|picture)\b")),
    ("music", re.compile(
        r"\b(music generation|make music|music)\b")),
    ("letters", re.compile(
        r"\b(open questions|letters|letter)\b")),
    ("backup", re.compile(r"\b(backup|back up|restore)\b")),
    ("voice", re.compile(
        r"\b(voice switch|hands-free|duplex|voice|listen button|"
        r"listen)\b")),
    ("desk", re.compile(
        r"\b(business desk|ledger|invoices|invoice|desk)\b")),
    ("files", re.compile(
        r"\b(ask my files|my files|document library|library|"
        r"files|scan-and-file|file access)\b")),
    ("research", re.compile(
        r"\b(claim ledger|research)\b")),
    ("calendar", re.compile(r"\b(calendar|radicale)\b")),
    ("diagnostics", re.compile(
        r"\b(diagnostics tab|diagnostics|review tab|"
        r"review list)\b")),
    ("switches", re.compile(
        r"\b(switches tab|private mode|master switch|switches|"
        r"switch)\b")),
)

# Facts and fallbacks are condensed from the shipped Guide
# text (gui/guide_text.py) — the real steps for each feature.
# must_mention: the words the brain's reply must carry (the
# fact check in reasoned.explain); every fallback carries
# them too, so the facts survive even with no brain.
FEATURES = {
    "tasks": {
        "facts": (
            "Tasks live on the Projects tab, in the Tasks box on "
            "the right — 'Tasks (saved as tasks.md in the project "
            "folder)'. Pick a project first, then type a task in "
            "and press Add task, or press Enter. 'Done / reopen' "
            "marks a task done with the date — a done task is "
            "never removed, and there is no delete button; to "
            "remove one, delete its line from tasks.md yourself, "
            "it is a plain text file. 'Run my list' works through "
            "the open tasks in order and reports what happened; "
            "'Stop' stops it. Buying, posting, sending, logging "
            "in, and private data never run silently — they stay "
            "'needs you'. A task can have a plan: press 'Plan "
            "steps' and the brain drafts 3-7 steps, shown to you "
            "first, and nothing runs until you press Go. The "
            "automation switch must be on (default OFF). The "
            "day's work is separate: a tasks file on the Desktop, "
            "one task per line — say 'handle my work for the "
            "day' and Wren works through it."),
        "fallback": (
            "Tasks live on the Projects tab, in the Tasks box on "
            "the right. Pick a project, type a task in, and press "
            "Add task (or Enter). 'Done / reopen' marks a task "
            "done with the date. 'Run my list' works through the "
            "open tasks in order. The automation switch must be "
            "on (default OFF). For the day's work, use a tasks "
            "file on the Desktop, one task per line, and say "
            "'handle my work for the day'."),
        "must_mention": ("Tasks", "Add task", "Run my list"),
    },
    "memory": {
        "facts": (
            "Memory is always on — there is no switch for any "
            "memory stuff, and memories never fade and never get "
            "deleted, they are archived. Search your memories on "
            "the Memory tab: Search, List all, People, "
            "Curiosities, Voice notes, and Smart search — or just "
            "ask in chat. A dated memory becomes a reminder: a "
            "memory is dated for a day, and when it fires it says "
            "what it is, when it is for, and where it came from, "
            "in one plain line. It fires once, on its date, never "
            "twice. Say 'forget' and a topic, and Wren stops "
            "bringing it up — but it remembers that you asked. "
            "Say 'remember this: ...' and it is kept as a dated "
            "voice note."),
        "fallback": (
            "Memory is always on — there is no switch for it. "
            "Search on the Memory tab, or just ask in chat. A "
            "dated memory becomes a reminder and fires once, on "
            "its date, in one plain line. Say 'forget' and a "
            "topic to stop bringing it up."),
        "must_mention": ("Memory tab", "reminder"),
    },
    "switches": {
        "facts": (
            "Switches live on the Switches tab. Every switch "
            "gates real code, not just a label — off means the "
            "feature cannot run at all, and nothing turns a "
            "switch on by itself. Master is the main on/off for "
            "everything (default ON): when it is off, tools stop "
            "and the brain does not generate. It is the only "
            "global off: when it is off, everything stops at "
            "once — no tools, no memory writes, no generation. "
            "Some things have no switch on "
            "purpose: memory has none, the business desk has "
            "none, the permission gate has none, and the safety "
            "floor has none. The permission gate passes "
            "everything Wren does on its own through it first: "
            "it asks first, then allows."),
        "fallback": (
            "Switches live on the Switches tab. Master is the "
            "main on/off (default ON) — when it is off, everything "
            "stops at once. Some things have no switch on "
            "purpose: memory, the business desk, the permission "
            "gate, and the safety floor."),
        "must_mention": ("Switches tab", "Master switch"),
    },
    "avatar": {
        "facts": (
            "The full-body avatar sits beside the chat window. "
            "Size: Big, Half, or Off — the buttons on the Chat "
            "tab. Big takes three quarters of the window, Half "
            "takes half, Off is full chat. The avatar switch "
            "(avatar beside the chat) defaults ON; off means the "
            "chat takes the whole window. Motion — idle sway, "
            "expressions and the wave, lips that move while "
            "speaking — can be turned off on a weak machine; the "
            "switch is on the Switches tab and on the Chat tab, "
            "in the row under the avatar size buttons. Window "
            "colour and text colour are picked on the Switches "
            "tab, with 'Reset to default' to go back. The avatar "
            "is a local picture — it reaches for no microphone, "
            "camera, screen or network."),
        "fallback": (
            "The avatar sits beside the chat window. Size: Big, "
            "Half, or Off — the buttons on the Chat tab. Motion "
            "can be turned off on a weak machine, on the "
            "Switches tab or the Chat tab. Window colour and text "
            "colour are picked on the Switches tab."),
        "must_mention": ("Big", "Half", "Off"),
    },
    "pictures": {
        "facts": (
            "Image generation makes a picture from words, on this "
            "PC, offline, with a downloaded picture model — SD "
            "1.5, 20 to 25 passes, minutes a picture on CPU, "
            "about 512 by 512. It needs a modern PC with at least "
            "8 GB of RAM and AVX2, plus the model files "
            "downloaded first (about 4.3 GB, once). Switch: image "
            "generation, default OFF. Pictures Wren makes, and "
            "pictures posted to chat, appear inline in the chat "
            "log next to the words. Say 'list pictures' to see "
            "the pictures under projects, 'show me <name>' to see "
            "one in chat, and 'open this picture' to open it in "
            "the system viewer. The Attach button posts a picture "
            "or a file to chat."),
        "fallback": (
            "Image generation makes a picture from words, on this "
            "PC, offline — SD 1.5, 20 to 25 passes, minutes a "
            "picture on CPU. It needs at least 8 GB of RAM and "
            "AVX2, plus the model files downloaded first (about "
            "4.3 GB). Switch: image generation, default OFF. "
            "Pictures appear inline in chat; say 'list pictures' "
            "to see them."),
        "must_mention": ("image generation", "SD 1.5"),
    },
    "music": {
        "facts": (
            "Music generation makes a short tune from words, on "
            "this PC, offline, with a downloaded music model — "
            "short instrumental tunes, up to 30 seconds. It needs "
            "a modern PC with at least 8 GB of RAM and AVX2, plus "
            "the model files downloaded first. Slow on CPU, "
            "minutes per short tune. Switch: music generation, "
            "default OFF. Music listening: ask in chat what the "
            "PC is playing and Wren listens for ten seconds to "
            "the PC's own sound and tells you what kind of music "
            "it sounds like, the mood, and the instruments it "
            "hears. It only listens when you ask; nothing is "
            "recorded and nothing is kept. It cannot name a song "
            "or tell you who made it, and it cannot write down "
            "lyrics."),
        "fallback": (
            "Music generation makes a short instrumental tune "
            "from words, up to 30 seconds, on this PC, offline. "
            "Switch: music generation, default OFF. Music "
            "listening: ask what the PC is playing and Wren "
            "listens for ten seconds and tells you what kind of "
            "music it sounds like. It only listens when you ask."),
        "must_mention": ("music generation", "30 seconds"),
    },
    "letters": {
        "facts": (
            "Wren's Open Questions is its own page, with its own "
            "chat box. Wren writes letters there — what it "
            "couldn't work out, what it is still carrying, what "
            "it guessed (labelled), what it got wrong, and "
            "questions for you. Wren writes only when something "
            "real is unfinished or unknown — never on a timer, "
            "never on a template. Letters show as messages, and "
            "you reply right there in the same box. Each letter "
            "shows its state: waiting (written, no reply yet), "
            "carried (a reply sits in the inbox, not yet read), "
            "answered (a reply has been read). A letter with no "
            "answer just waits — nothing nags, nothing expires. "
            "By voice: when letters are waiting, Wren offers "
            "once — say 'talk about them now' and it reads the "
            "waiting letters one by one, oldest first, and takes "
            "your spoken answers as replies; say 'skip' to move "
            "past one, or 'stop' to leave the rest for later. "
            "There is no switch for letters."),
        "fallback": (
            "Open Questions is its own page with its own chat "
            "box. Letters show as messages — waiting, carried, "
            "or answered — and you reply right there in the same "
            "box. By voice, say 'talk about them now' and Wren "
            "reads them one by one, oldest first. There is no "
            "switch for letters."),
        "must_mention": ("Open Questions", "waiting"),
    },
    "backup": {
        "facts": (
            "Automatic daily backup copies your work (projects "
            "and memory files) to a dated backup folder once a "
            "day, keeping the last 7. Everything stays on this "
            "machine. Switch: automatic daily backup, default ON "
            "— off means no automatic backup, so run 'Backup now' "
            "by hand when one is wanted. Manual backup and "
            "restore: an 'Export backup...' button makes one "
            "portable file, and a 'Restore backup...' button "
            "reads back a file you pick. They sit in the Backups "
            "box on the Projects tab, next to 'Backup now'. Every "
            "file inside carries a sha256 hash in the manifest, "
            "and restore checks the manifest FIRST: a hash that "
            "does not match, a file with no manifest entry, a "
            "secret file smuggled in, or a path that would escape "
            "the tree refuses the WHOLE restore, and the message "
            "names the file. Before anything is overwritten, your "
            "current files are copied to a dated folder, so a bad "
            "restore can be undone. Wren never moves the file "
            "between devices — that is yours to do."),
        "fallback": (
            "Automatic daily backup copies your work to a dated "
            "folder once a day, keeping the last 7. Switch: "
            "automatic daily backup, default ON — off means no "
            "automatic backup, so run 'Backup now' by hand when "
            "one is wanted. For a manual backup, use 'Export "
            "backup...' and 'Restore backup...' in the Backups "
            "box on the Projects tab. Restore checks every file's "
            "hash first and refuses the whole restore if anything "
            "does not match."),
        "must_mention": ("Backup now", "Export backup"),
    },
    "voice": {
        "facts": (
            "Voice: replies are spoken out loud and the Listen "
            "button hears speech, using the offline voice models "
            "on this machine. Off means text only. It needs a "
            "voice model and a microphone to listen. Switch: "
            "voice, default OFF. Hands-free listening listens "
            "continuously and sends what was heard after a few "
            "seconds of silence — 5 or 7 seconds, your pick. Off "
            "means only the Listen button hears anything. It "
            "needs Voice on, a microphone, and the offline voice "
            "model. Stop any time from the Chat tab. Duplex "
            "listening finishes what is being said while "
            "listening at the same time, then answers what was "
            "heard — headphones are recommended, because through "
            "speakers the reply can feed back into the "
            "microphone. It only works while Voice is on. Voice "
            "separation tells voices apart while listening, as "
            "Guest Voice 1, 2, 3 — for this session only, "
            "forgotten when the listen ends, never saved, never "
            "used to name anyone, and it stores no voiceprint, "
            "ever."),
        "fallback": (
            "Voice: replies are spoken out loud and the Listen "
            "button hears speech, using the offline voice models "
            "on this machine. Switch: voice, default OFF. "
            "Hands-free listening listens continuously and sends "
            "what was heard after a few seconds of silence. "
            "Duplex listening answers what was heard while still "
            "listening — headphones recommended."),
        "must_mention": ("Listen", "hands-free"),
    },
    "desk": {
        "facts": (
            "The business desk is always available — there is no "
            "switch for it, on purpose. It lives in the Tools "
            "tab's Business desk section. Wren is a companion "
            "first who can do business stuff; the desk is one "
            "capability among many, never what Wren is. Invoices, "
            "quotes, receipts, letters and simple reports from "
            "templates. Every number, date, total and invoice "
            "number comes from code, never from the model — the "
            "model supplies only short free-text fields, like a "
            "line description or a note. The ledger keeps the "
            "money books: income, expenses, payments received, "
            "credit notes, and reversals, in a real database. A "
            "mistake is reversed, never deleted — there is no "
            "delete function anywhere, and a sent invoice can "
            "never be deleted or overwritten. Tax figures are "
            "never presented as certain."),
        "fallback": (
            "The business desk lives in the Tools tab's Business "
            "desk section, and there is no switch for it — it is "
            "always available. Invoices, quotes, receipts, "
            "letters and simple reports from templates. The "
            "ledger keeps the money books: income, expenses, "
            "payments received, credit notes, and reversals. A "
            "mistake is reversed, never deleted."),
        "must_mention": ("Business desk", "ledger"),
    },
    "files": {
        "facts": (
            "File access lets Wren touch files for chores — "
            "tidying a folder, finding a lost file, drafting a "
            "document. Tidying only ever moves files, never "
            "deletes them. Switch: file access, default ON. Ask "
            "my files lets Wren read the papers in your library "
            "folders — Documents and the projects folder, unless "
            "you change them — and answer questions from them, "
            "quoting the file, the section or page, and the date. "
            "If your papers do not have the answer, it says so — "
            "it never guesses. Nothing in the library is ever "
            "changed, moved, or shared, and nothing in a file "
            "ever becomes a memory on its own. If two of your "
            "files disagree, Wren shows you both instead of "
            "picking one. The Memory tab has a Document library "
            "section with the same operations: Ask, Status, Scan, "
            "Embed, and Add / Remove / List folders. Switch: ask "
            "my files, default OFF. Scan-and-file files your "
            "papers: put a scan in the scan folder and Wren reads "
            "it, tags it, and files it — but only after you say "
            "yes."),
        "fallback": (
            "File access lets Wren touch files for chores — "
            "tidying only ever moves files, never deletes them. "
            "Switch: file access, default ON. Ask my files reads "
            "the papers in your library folders and answers from "
            "them, quoting the file, section, and date — and says "
            "so when your papers do not have the answer. Switch: "
            "ask my files, default OFF."),
        "must_mention": ("ask my files", "library"),
    },
    "research": {
        "facts": (
            "Wren keeps a 'still don't know' list — a real "
            "research queue, each question carrying its last "
            "attempt date, what was tried, and a retry date. It "
            "researches on its own on think ticks: one question "
            "per tick, the one blocking the most work first, "
            "otherwise the oldest unanswered — and only when its "
            "retry date has arrived. The claim ledger is one row "
            "per claim: the claim in plain words, its source, "
            "the date checked, confidence, and the unresolved "
            "question it still carries. Two independent sources "
            "agreeing verify a claim (85% confidence); one "
            "trusted source alone leaves it qualified (60%, 'not "
            "yet cross-checked'). Disagreement is described, "
            "never averaged. An unverifiable claim ends removed, "
            "qualified, or recorded unresolved — never presented "
            "as fact. On the command line: research <query>."),
        "fallback": (
            "Wren keeps a 'still don't know' list and researches "
            "one question per think tick. The claim ledger holds "
            "one row per claim — the claim, its source, the date "
            "checked, and confidence. Two independent sources "
            "agreeing verify a claim; one trusted source alone "
            "leaves it qualified. On the command line: research "
            "<query>."),
        "must_mention": ("claim ledger", "research"),
    },
    "calendar": {
        "facts": (
            "Ask 'what's on today' or 'what's on tomorrow' in "
            "chat and Wren reads the local calendar back in plain "
            "words — the day's events with their times — or "
            "'nothing on today'. The local calendar has two "
            "halves: the .ics file exchange — import a local .ics "
            "file and export Wren's deadlines as .ics you can "
            "import (one-way import plus one-way export, no "
            "two-way sync, no Google or Outlook account) — and "
            "the local calendar store, a plain file the exchange "
            "reads from and writes to. Re-importing the same file "
            "never duplicates; conflicts are reported, never "
            "silently merged. Radicale is your own calendar and "
            "contacts server on your PC, synced to your phone — "
            "PC off or server unreachable means the phone and the "
            "app still show the last synced copy and say it is "
            "stale, never a silent blank. Writes when the server "
            "is down are saved locally and marked pending, then "
            "pushed when it comes back."),
        "fallback": (
            "Ask 'what's on today' or 'what's on tomorrow' in "
            "chat and Wren reads the local calendar back in plain "
            "words. The local calendar works by .ics file "
            "exchange — import a local .ics file, export deadlines "
            "as .ics — with no two-way sync and no Google or "
            "Outlook account. Radicale is your own calendar and "
            "contacts server on your PC, synced to your phone."),
        "must_mention": ("calendar", "Radicale"),
    },
    "diagnostics": {
        "facts": (
            "The Diagnostics tab has a 'Run diagnostics' button: "
            "green/red checks with a fix for every check, plus "
            "the backup log (last export, last import, and any "
            "rejected import with its reason). It also shows "
            "retrieval timing — how long memory searches take. "
            "The Review tab is where questions wait and where "
            "runs are reported. The review list: answer questions "
            "in a batch, in plain words; allow once, for one run "
            "only, or deny always. Run reports: every report "
            "until a job type has earned trust, then a sample — "
            "every 10th run, plus any run that was not clean. Ask "
            "'What did you do yesterday?' and Wren answers from "
            "the activity record — the full record with evidence, "
            "blind spots included."),
        "fallback": (
            "The Diagnostics tab has a 'Run diagnostics' button: "
            "green/red checks with a fix for every check, plus "
            "the backup log. The Review tab is where questions "
            "wait — answer them in a batch, in plain words; allow "
            "once, for one run only, or deny always. Ask 'What "
            "did you do yesterday?' and Wren answers from the "
            "activity record."),
        "must_mention": ("Diagnostics tab", "Review tab"),
    },
}


def match_feature_help(text):
    """The feature key a "how do I use X" question is about,
    or None. The framing alone never matches — a feature name
    must be present too — so knowledge questions, greetings
    and run-the-tasks asks fall through untouched. A negated
    turn ("don't teach me how to use the Tasks screen") is
    never a help question. Never raises."""
    try:
        raw = text or ""
        if not raw.strip():
            return None
        low = " ".join(raw.lower().split())
        if _CONTENTS_RE.search(low):
            return None
        framing = _HELP_FRAMING_RE.search(low)
        if framing is None:
            return None
        if _pm is not None:
            try:
                if _pm.negated_before(raw, framing.start()):
                    return None
            except Exception:
                pass
        for key, name_re in _FEATURE_RES:
            if name_re.search(low):
                return key
        return None
    except Exception:
        return None


def is_feature_help(text):
    """True when the turn is a "how do I use X" question about
    a feature this door knows — the gate the do-channel
    shortlist uses, so a help question shortlists nothing and
    the decision brain can never route it to an action door
    (the day runner above all). Never raises."""
    try:
        return match_feature_help(text) is not None
    except Exception:
        return False


def handle_chat_turn(text, switches=None, base=None,
                     generate_fn=None):
    """The feature-help door: a "how do I use X" question is
    answered here — the door gathers the true facts for that
    feature and the brain explains them in its own words
    (``reasoned.explain``), or the plain help text when no
    brain is loaded. Returns the reply, or None when the turn
    is not a help question. After a match it never returns
    None: the turn must not fall through to the backup, music
    or day doors. Never raises."""
    try:
        key = match_feature_help(text)
    except Exception:
        return None
    if key is None:
        return None
    # A match exists: never return None from here on — the turn
    # must not fall through to the backup, music or day doors —
    # and never raise: any failure below gets a plain reply.
    try:
        entry = FEATURES[key]
        try:
            from tools import reasoned as _reasoned
            return _reasoned.explain(
                entry["facts"], entry["fallback"],
                entry["must_mention"], generate_fn)
        except Exception:
            return entry["fallback"]
    except Exception:
        return ("I could not answer that help question just now — "
                "try asking again.")
