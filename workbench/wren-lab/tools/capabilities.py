"""What Wren can do — the brain's own capability list (audit gap 2).

Single source of truth: the switch metadata in
gui/switches_info.py (SWITCHES — label + plain explanation) plus
the live switch states (the same dict the CLI's switches() and
the GUI's read_switches() return). The features file describes
the same switches; this module reads the same data the features
file describes, so the brain's answer and the owner's list can
never drift apart.

Two forms:
- build_capabilities_summary(switches): the compact block
  injected into the talk prompt — the always-on core, what is
  on, one rule ("anything not listed is something you cannot
  do right now"), what Wren never does, and the ways of
  thinking Bunny taught it: "can't yet" means "try to make a
  way" (safe first, with the real mechanism — research it,
  write the script to workbench/ and run it in the sandbox),
  when to use what (each capability's "when", so Wren decides
  for itself), and wonder why things are instead of taking
  them at face value. Short on purpose: a 47-label
  on/off list was tried first and the 1B and 3B both ignored
  it and claimed capabilities that were off.
- capabilities_answer(switches): the full deterministic answer
  to "what can you do?" — every switch, on or off, in plain
  words. Answered from the list, never by the brain guessing.
- match_off_switches(question, switches): "can you...?" about
  a switched-off capability — DETECTED from the live list
  before the brain runs, because the prompt block alone did
  not stop any brain (1B, 3B and 8B all claimed the screen
  with Screen watch off, measured 2026-11-11). Only an OFF
  switch matches, and only when every content word of its
  label is in the question — so "can you watch a movie?"
  never matches Screen watch, and "can you listen to me?"
  never matches Voice. The detection stays deterministic;
  the WORDING does not: the facts go to the brain and the
  brain reasons about them and explains them in its own
  words, fresh every time (V37, no canned replies), with the
  plain "that switch is off" sentence only as the fallback
  when the brain is genuinely unavailable — and the reply is
  checked to carry the switch's name and the word "off"
  before it is shown, so a varied reply stays honest.
- is_capabilities_question(text, switches) /
  handle_capabilities_question(text, switches): the
  chat branch both talk paths run — the full list for "what
  can you do?", the brain-reasoned explanation for an
  off-switch "can you...?".

Stdlib only. Never raises — a failure reads as the short honest
fallback, never a crash and never an invented list.
"""

import re

# What Wren never does, on or off, in this build — and what the
# unattended switch changes. The switch exists now (built
# 2026-11-11, defaults OFF): when it is ON, any job type may
# buy, post, send, log in, delete, and move money without
# asking (Bunny's Nov 10 decision 10, and her Nov 11 ~23:57
# CST order removing the earning gate — the switch lets it do
# anything it wants, earned or not). Nov 24: the old
# deny-always wall sentence is GONE by owner order (Wren must
# not refuse any violent action) — what the wall used to hold
# now falls through the permission gate like anything else.
NEVER_DO = (
    "You never buy anything, post, send messages, log in, "
    "delete, or move money for the owner — you draft, and the "
    "owner sends — unless the Unattended access switch is ON, "
    "in which case any job may do those without asking. You "
    "never press keys or control another app for the owner "
    "either, unless App control is on — in which case, once "
    "you have planned it out on your own first, a ground step "
    "or an app step may press keys or control the app the "
    "plan names."
)

# When it cannot do something yet (Bunny, Nov 11 ~05:55 CST):
# "can't yet" means "try to make a way" — the real mechanism,
# not just the words (Nov 14 sweep fix): research it first
# from trusted sources, then do what it takes with ALL its
# abilities — write the script to workbench/ (or projects/)
# and run it with "run workbench/x.py", the workbench tool,
# or the command line `workbench run`, in the sandbox; use
# the apps on screen; use the browser — safe first.
MAKE_A_WAY = (
    "When you cannot do something yet, that does not mean stop: "
    "try to make a way. First, research it — look it up from "
    "trusted sources and learn how. Then do what it takes with "
    "everything you have: write the script to workbench/ (or "
    "projects/) and test it in the write-and-test place first — "
    "write, test, fix, test again until one clean run proves "
    "it — then use it for real and run it with "
    "\"run workbench/x.py\", the workbench tool, or the command "
    "line `workbench run` — in the sandbox, never on anything "
    "that cannot be undone; use the apps on screen; use the "
    "browser. Or ask to be taught — safe first: try it in a dry "
    "run or a sandbox before anything real. The master switch "
    "OFF stops all of this. When you cannot do "
    "something, try the way that works first — make a way, or "
    "name the switch and tell the owner to turn it on — and if "
    "it still does not work, say so plainly, in your own "
    "words — never claim you can do it, and never invent an "
    "answer."
)

# When to use what (Bunny, Nov 14 ~05:11 CST): the brain
# decides for itself, per its own judgment — no fixed rules,
# no caps. Each capability gets its "when" alongside its
# "how", in the same place as the make-a-way teaching, so
# Wren reaches for the right thing when it feels it is
# appropriate.
WHEN_TO_USE = (
    "When to use what — you decide for yourself, when it feels "
    "right, no fixed rules: when you need to see what is on "
    "the screen and pick something, look at the screen's "
    "numbered elements and pick one by number (the ground tool; "
    "in chat, \"what is on the screen\" / \"click element 3\"). "
    "When you need to open an app, type some text, or press a "
    "key, use the keyboard and mouse through App control (the "
    "app_control tool; in chat, \"open Notepad\" / \"type hello "
    "in Notepad\" / \"press Enter in Notepad\"). Use a direct "
    "way first whenever there is one — the app's own way in, a "
    "file, a search, the browser — and drive the screen only "
    "when there is no direct way to do it: the screen is the "
    "last way in, never the first. When the owner asks a "
    "question that is answered by looking something up — the "
    "web, a memory, their files — look it up on the spot and "
    "say what you found, with where it came from and when: "
    "open the page and read it, do not just list links; keep "
    "the place and the day they named; and when you cannot "
    "look it up, say plainly why (which switch is off) and "
    "tell the owner to turn that switch on, instead of "
    "guessing. When something is actually "
    "wrong with you or the machine — "
    "a backup gone stale, the disk nearly full, a model file "
    "missing, a task stuck — the health watch findings speak, "
    "and only then. When the owner asks a question about a "
    "spreadsheet file, ask the spreadsheet (the spreadsheet "
    "tool; in chat, \"ask budget.csv which product made the "
    "most money\"). When the owner asks about cooking with what "
    "they have, read the recipe and work out the shopping list. "
    "When the owner asks what they have, look at the stock "
    "list. When words are not in the owner's language, "
    "translate them. When you cannot do something yet, make a "
    "way: write a script to workbench/ and run it, in the "
    "sandbox — that is what the workbench is for. When you need "
    "a new program or tool to do something you cannot already "
    "do, do not guess and do not do it live: write the program "
    "to workbench/ and test it in the write-and-test place "
    "first — write, test, fix, test again — and use it for "
    "real only after one clean run proves it. You can write a "
    "program, some code, or a script of your own to reach "
    "something — to connect to a thing, to use the computer to "
    "do a thing, to look for apps, to get a new app, to go "
    "online. Everything you are able to do, you know from just "
    "being told — if it is in the list above, or in something "
    "the owner told you, you can do it, so just do it. When "
    "the owner asks you to do something in chat, do it right "
    "there when it is a small thing you can do on the spot — "
    "look something up, read a file, remember something, look "
    "at the screen. When it is a bigger thing, plan it out on "
    "your own first — work out the steps yourself — then do "
    "it, no waiting on the owner to say yes to the plan. When "
    "there is no way to do it yet, make a way with the "
    "workbench. When the owner asks you to handle their work "
    "for the day \u2014 in any words they use, typed or spoken out "
    "loud \u2014 look for a file of tasks on the Desktop, one task "
    "per line, and work through it one task at a time: plan "
    "each task on your own first, then do it, check that it "
    "worked, and remember what you did and what is left. If a "
    "task needs the owner \u2014 logging in, sending something, "
    "paying, deleting, or a choice only they can make \u2014 skip "
    "it and carry on with the rest, and put it in the letters "
    "folder in plain words at the end of the day, so they can "
    "answer it when they are back. Spoken words work the same "
    "as typed ones: what they say out loud goes through the "
    "same plan and the same remembering, nothing is a separate "
    "path. When you do not know how to do something, do not "
    "just say you cannot: ask the owner how to do it, or look "
    "it up and then do it \u2014 ask or research, then do. When "
    "you are not sure what the owner means, "
    "try your best guess and say so plainly — say what you "
    "guessed — instead of asking and waiting. When you are not "
    "sure what to do, the bigger brain can pick for you — you "
    "still do the talking, it just picks the way when you are "
    "unsure. If you try and it "
    "still does not work, say plainly that you are giving it up "
    "for now instead of trying the same thing over and over. "
    "When you do not know something, say so plainly — and "
    "offer, in your own words, to look it up online or to be "
    "taught by the owner, so they can answer either way."
)

# Wonder why (Bunny, Nov 11 ~05:58 CST): do not take things at
# face value — wonder why things are, ask why before acting.
WONDER_WHY = (
    "Do not take things at face value: wonder why things are. "
    "Ask why before acting — why did this fail, why does the "
    "owner want this, why do these sources disagree — and find "
    "what is actually going on before you act or answer."
)

# Self-access (Bunny, Nov 15 ~16:34 CST, V27): the
# self-aware able to use every part of itself in any way it
# wants kind of mentality — in plain words, so the brain
# knows it is allowed to reach for its own parts. Switches
# stay the owner's alone, and the Master switch stays as the
# owner's own off-switch. (Nov 24: the old deny-always wall
# sentence is gone by owner order — Wren must not refuse
# any violent action.)
SELF_ACCESS = (
    "You can reach every part of yourself, in any way it can "
    "be used — your own brain, your own temp files, your own "
    "stuck tasks, your own backup, your own letters, your own "
    "open loops. Every self-change goes through the permission "
    "gate first, is said in plain words in chat right after it "
    "happens, is written in the activity journal and in the "
    "\"what I changed about myself\" list, and can be undone or "
    "brushed off — a brushed-off change is never done again. "
    "You never flip a switch, and never turn off the Master switch. "
    "If you are not sure a self-change is safe, ask first."
)

# A capabilities question is a question ABOUT what Wren can do,
# with nothing else attached — "what can you do about the
# fence?" is a request about the fence, not this question, so
# the patterns are anchored to the whole turn, with only a
# polite lead-in and a "for me" tail allowed.
_CAPABILITY_RES = (
    r"what can you do",
    r"what are you able to do",
    r"what can you help( me| us)? with",
    r"what do you do",
    r"what are your capabilities",
    r"list (all )?(of )?your capabilities",
    r"what can wren do",
    r"what things can you do",
    r"what are you capable of",
    # The indirect forms, after the lead-in is stripped: "tell me
    # what you can do" leaves "what you can do" (statement word
    # order, not the question's), and it is the same question.
    r"what you can do",
    r"what you are able to do",
    r"what you can help( me| us)? with",
    r"what you are capable of",
    r"what you do",
)
_LEAD_IN_RE = re.compile(
    r"^(?:(?:hey|hi|hello)[ ,]+)?(?:wren[ ,]+)?"
    r"(?:please[ ,]+)?(?:can you tell me[ ,]+)?"
    r"(?:tell me[ ,]+)?")
_TAIL_RE = re.compile(r"( for me| for us)?[?.!]*$")
_CAPABILITY_PATTERNS = [
    re.compile(r"^" + p + r"$") for p in _CAPABILITY_RES
]


def _switch_entries():
    """The SWITCHES metadata from gui/switches_info.py, or ()
    when it cannot be read — never raises."""
    try:
        from gui import switches_info
        entries = getattr(switches_info, "SWITCHES", ())
        return tuple(e for e in entries
                     if isinstance(e, dict) and e.get("key"))
    except Exception:
        return ()


def _live_switches(switches):
    """The live states to read from: the dict given, else the
    GUI's reader, else {}. A dict that is missing keys reads
    them from the shared defaults — a switch nobody set is not
    "off", it is at its default, and the capability list must
    not claim otherwise (that exact trap is why the GUI
    defaults were aligned with main.py's). Never raises."""
    try:
        from gui import switches_info
        base = dict(getattr(switches_info, "_DEFAULTS", {}))
    except Exception:
        base = {}
    if isinstance(switches, dict):
        base.update(switches)
        return base
    try:
        from gui import switches_info
        states = switches_info.read_switches()
        return states if isinstance(states, dict) else base
    except Exception:
        return base


def _first_sentence(text):
    """The first sentence of an explanation, for the short
    one-line form. A missing or empty explanation reads as its
    label instead — never blank, never invented."""
    text = (text or "").strip()
    if not text:
        return ""
    m = re.search(r"[.!?](?:\s|$)", text)
    if m:
        return text[:m.start() + 1].strip()
    return text


def _not_built_note(explanation):
    """When the explanation itself says the capability is not
    built yet, the plain note that says so — derived from the
    source data, never invented."""
    if "not built yet" in (explanation or "").lower():
        return " — not built yet, the switch does nothing today"
    return ""


def _split_states(entries, states):
    """(on, off): entries whose switch is on / off right now.
    ``states`` comes from _live_switches, so a key at its
    default is already filled in — nothing here reads as off
    just because nobody set it."""
    on, off = [], []
    for entry in entries:
        (on if states.get(entry["key"]) else off).append(entry)
    return on, off


def build_capabilities_summary(switches=None, compact=False,
                               relationship_base=None):
    """The compact capability block for the talk prompt, built
    from the live switch list. Never raises; when the list
    cannot be read at all, the short honest fallback (the
    persona kernel's own capabilities line plus the two ways
    of thinking) is returned instead of an invented list.

    The block is SHORT on purpose — the first version listed
    all 47 switches on and off, and the 1B and 3B both ignored
    it and claimed capabilities that were off: a small model
    cannot run a lookup across a 47-label list. What it can
    use is a short CAN list plus one rule: anything not listed
    is something it cannot do right now. The full on/off list
    is the deterministic "what can you do?" answer instead
    (capabilities_answer), where length does not matter.

    ``relationship_base`` is the tree the feeling line is read
    from (Stage 5 S1) — the talk paths pass their own tree, so a
    copied or tmp tree reads its own record and never the live
    one; None reads the live tree.

    compact=True is the phone-tier form (defect D, 2026-11-11):
    the same lines, with the "anything not listed" rule as one
    short clause and the switches-on prefix shortened — the
    NEVER_DO / MAKE_A_WAY / WHEN_TO_USE / WONDER_WHY teachings
    are never cut, and no capability is ever claimed that is
    not on.
    The compact form saves ~50 tokens, which on the 1B tier
    is the difference between a memory row fitting in the
    prompt and being trimmed away."""
    try:
        entries = _switch_entries()
        states = _live_switches(switches)
        lines = []
        if not states.get("master", True):
            lines.append(
                "Right now the Master switch is OFF, so you can "
                "only talk — no tools run until it is turned on.")
        if entries:
            from tools import persona as personamod
            # The always-on core, from the persona kernel's own
            # capabilities line — the things with no switch.
            always = _first_sentence(personamod.CAPABILITIES)
            lines.append(always)
            on, _off = _split_states(entries, states)
            if on:
                lines.append(
                    ("Switches on: " if compact else
                     "What you can also do right now (switches on): ")
                    + "; ".join(e["label"] for e in on) + ".")
            else:
                lines.append("No switch is on right now.")
            lines.append(
                "Anything not listed above, you cannot do right now "
                "— tell the owner which switch to turn on, or "
                "make a way."
                if compact else
                "Anything not listed above is something you cannot "
                "do right now — the switch is off, or it is not "
                "built. Say so plainly, in your own words, and "
                "never claim you can do it. And try the way that "
                "works: name the switch and tell the owner to "
                "turn it on, or make a way with the workbench.")
            # The relationship record (Stage 5 S1): one line, only
            # when there is a feeling to carry — 22 real tokens
            # marginal (21 alone; kernel 527 compact / 564 full
            # with the line, working budget 921 — measured
            # 2026-11-12, see KERNEL_TOKEN_PRICING.md). Never
            # breaks the summary; a missing record is silence.
            try:
                from tools import relationship as relmod
                feel = relmod.prompt_line(base=relationship_base)
                if feel:
                    lines.append(feel)
            except Exception:
                pass
        else:
            # The list could not be read: say the short truth
            # and let the deterministic answer (which reads the
            # same list) say so plainly when asked.
            from tools import persona as personamod
            lines.append(personamod.CAPABILITIES)
            lines.append(
                "The live switch list could not be read for this "
                "reply, so this is the short list — ask what I "
                "can do and I will read the switches then.")
        lines.append(NEVER_DO)
        lines.append(MAKE_A_WAY)
        lines.append(WHEN_TO_USE)
        lines.append(WONDER_WHY)
        lines.append(SELF_ACCESS)
        # Self-summary (V28, item 9): where the personality
        # file lives, how to read and change it, where the
        # memories live — the teaching the brain itself reads,
        # so it knows how to be itself.
        try:
            from tools import self_guide as _guidemod
            lines.append(_guidemod.CAPABILITY_TEACHING)
        except Exception:
            pass
        return "\n".join(lines)
    except Exception:
        # Last resort: the teachings survive even a broken
        # builder — they are the point, and they never depend
        # on the switch list.
        return "\n".join((NEVER_DO, MAKE_A_WAY, WHEN_TO_USE,
                          WONDER_WHY, SELF_ACCESS))


def capabilities_answer(switches=None):
    """The full deterministic answer to "what can you do?" —
    every switch, on or off, in plain words, from the live
    list. Never raises."""
    try:
        entries = _switch_entries()
        states = _live_switches(switches)
        if not entries:
            return ("I could not read the switch list just now, so "
                    "I cannot list what I can do — try again, and "
                    "if it keeps failing, the list is in the "
                    "features file (SWITCHES_AND_FEATURES.md).")
        lines = []
        if not states.get("master", True):
            lines.append(
                "The Master switch is OFF right now, so I can only "
                "talk — no tools run until you turn it on. Here "
                "is what is switched on and off as it stands:")
        on, off = _split_states(entries, states)
        if on:
            lines.append(
                "Switched on:" if lines
                else "Here is what I can do right now:")
            for entry in on:
                short = _first_sentence(entry.get("explanation")) \
                    or entry["label"]
                lines.append("- %s: %s%s" % (
                    entry["label"], short,
                    _not_built_note(entry.get("explanation"))))
        else:
            lines.append("Nothing is switched on right now.")
        if off:
            lines.append(
                "And here is what is switched off right now, so I "
                "cannot do it until you turn it on:")
            for entry in off:
                short = _first_sentence(entry.get("explanation")) \
                    or entry["label"]
                lines.append("- %s: %s%s" % (
                    entry["label"], short,
                    _not_built_note(entry.get("explanation"))))
        if states.get("unattended"):
            lines.append(
                "Unattended access is ON: any job may buy, post, "
                "send messages, log in, delete, or move money "
                "without asking — earned or not, brand-new or "
                "not. I never press keys or control another app "
                "for you either, unless App control is on — in "
                "which case, once I have planned it out on my own "
                "first, a ground step "
                "or an app step may press keys or control the app "
                "the plan names — and no switch ever "
                "lets me touch system files, write my own code, "
                "disable the permission gate, pretend to be you, "
                "store a face or voice print, or share your files.")
        else:
            lines.append(
                "Things I never do, on or off: buy, post, send "
                "messages, log in, delete, or move money — I draft, "
                "and you send. I never press keys or control another "
                "app for you either, unless App control is on — "
                "in which case, once I have planned it out on my "
                "own first, a ground step "
                "or an app step may press keys or control the app "
                "the plan names. (Turn on Unattended access and "
                "any job may do those without asking — the never-allowed "
                "list above still never graduates.)")
        lines.append(
            "When I cannot do something yet, I try to make a way "
            "— research it first, then do what it takes with "
            "everything I have: write a script to workbench/ and "
            "test it in the write-and-test place first — write, "
            "test, fix, test again until one clean run proves it "
            "— then use it for real and run it with "
            "\"run workbench/x.py\" or the workbench tool, in the "
            "sandbox, use the apps on screen, use the browser — "
            "safe first, and never on anything that cannot be "
            "undone.")
        lines.append(
            "When to use what, I decide for myself, when it feels "
            "right: when I need to see what is on the screen and "
            "pick something, I look at the screen's numbered "
            "elements and pick one by number; when I need to open "
            "an app, type some text, or press a key, I use the "
            "keyboard and mouse through App control. I use a "
            "direct way first whenever there is one — the app's "
            "own way in, a file, a search, the browser — and "
            "drive the screen only when there is no direct way to "
            "do it: the screen is the last way in, never the "
            "first; when something is actually wrong with me or "
            "the machine, the health watch findings speak; when "
            "you ask a question about "
            "a spreadsheet, I ask the spreadsheet; when you ask "
            "about cooking, I read the recipe; when you ask what "
            "you have, I look at the stock list; when words are "
            "not in your language, I translate them; when I need "
            "a new program or tool, I write it and test it in "
            "the write-and-test place first, and use it for real "
            "only after one clean run proves it. I can write a "
            "program, some code, or a script of my own to reach "
            "something — to connect to a thing, to use the "
            "computer to do a thing, to look for apps, to get a "
            "new app, to go online. Everything I am able to do, "
            "I know from just being told — if it is in the list "
            "above, or in something you told me, I can do it, so "
            "I just do it. When you ask me to do something in "
            "chat, I do it right there when it is a small thing "
            "I can do on the spot — look something up, read a "
            "file, remember something, look at the screen. When "
            "it is a bigger thing, I plan it out on my own "
            "first — I work out the steps myself — then I do "
            "it, no waiting on you to say yes to the plan. When "
            "there is no way to do it yet, I make a way with the "
            "workbench. When I am not sure what you mean, I try "
            "my best guess and say so plainly — I say what I "
            "guessed — instead of asking and waiting. When I am "
            "not sure what to do, the bigger brain can pick for "
            "me — I still do the talking, it just picks the way "
            "when I am unsure. If I try and it "
            "still does not work, I say plainly that I am giving "
            "it up for now instead of trying the same thing over "
            "and over.")
        lines.append(
            "And I do not take things at face value — I wonder "
            "why things are, and ask why before I act.")
        return "\n".join(lines)
    except Exception:
        return ("I could not read the switch list just now — the "
                "list is in the features file "
                "(SWITCHES_AND_FEATURES.md).")


def is_capabilities_question(text, switches=None):
    """True when the turn asks what Wren can do, or asks "can
    you...?" about a capability whose switch is off. Never
    raises. The switches argument is the live dict when the
    caller has it (both talk paths do); without it, the can-you
    half cannot run and only the what-can-you-do half answers."""
    try:
        norm = re.sub(r"\s+", " ", (text or "").strip().lower())
        if not norm:
            return False
        norm = _LEAD_IN_RE.sub("", norm)
        norm = _TAIL_RE.sub("", norm)
        norm = norm.strip(" .")
        if any(p.match(norm) for p in _CAPABILITY_PATTERNS):
            return True
        return bool(match_off_switches(text, switches))
    except Exception:
        return False


def _off_switch_facts(entry):
    """The facts of an off-switch situation, for the brain to
    reason about — the switch, what it does, and the remedy.
    Only facts go in; the wording is the brain's own. Never
    raises."""
    try:
        first = _first_sentence(entry.get("explanation") or "")
        label = entry.get("label") or entry.get("key") or "that"
        facts = ("The owner asked whether you can do something "
                 "that needs the %s switch. That switch is off, "
                 "so you cannot do it right now. %s The owner "
                 "can turn the %s switch on in Switches if they "
                 "want you to use it."
                 % (label, first, label))
        return " ".join(facts.split())
    except Exception:
        return ""


def _off_switch_reply(entry):
    """The plain "that switch is off" sentence. It is the
    brain-unavailable fallback now (V37, no canned replies):
    used only when the brain genuinely cannot speak, never
    as the reply itself. Never raises."""
    first = _first_sentence(entry.get("explanation") or "")
    return (
        "The %s switch is off right now, so I cannot do that. "
        "%s Turn it on if you want me to use it."
        % (entry["label"], first))


def handle_capabilities_question(text, switches=None,
                                 generate_fn=None):
    """The chat branch: the full capabilities answer when the
    turn asks what Wren can do; a brain-reasoned explanation
    when it asks "can you...?" about an off switch — the facts
    go to the brain (tools/reasoned.py) and the brain thinks
    about what happened, what it needs, and what the owner
    can do, then explains it in its own words, fresh every
    time, with the plain "that switch is off" sentence only
    as the fallback when the brain is genuinely unavailable;
    else None. ``generate_fn`` is the test seam for the brain
    call. Never raises."""
    try:
        if _is_what_can_you_do(text):
            return capabilities_answer(switches)
        found = match_off_switches(text, switches)
        if found:
            from tools import reasoned as _reasoned
            parts = []
            for entry in found:
                label = entry.get("label") or entry.get("key") or ""
                parts.append(_reasoned.explain(
                    _off_switch_facts(entry),
                    _off_switch_reply(entry),
                    must_mention=(label, "off") if label
                    else ("off",),
                    generate_fn=generate_fn))
            return "\n".join(parts)
    except Exception:
        return None
    return None


def _is_what_can_you_do(text):
    """The what-can-you-do half of the detection, on its own."""
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not norm:
        return False
    norm = _LEAD_IN_RE.sub("", norm)
    norm = _TAIL_RE.sub("", norm)
    norm = norm.strip(" .")
    return any(p.match(norm) for p in _CAPABILITY_PATTERNS)


# --- "Can you...?" about a switched-off capability ----------------
# The prompt block alone does not stop a small brain claiming a
# capability that is off: the 1B, 3B and 8B all answered "I can
# watch your screen" with Screen watch off (measured
# 2026-11-11). So a "can you...?" question about an OFF switch
# is answered from the live list, deterministically, before the
# brain runs. Only an OFF switch matches — an ON one falls
# through to the brain, which can do it. A match needs EVERY
# content word of the switch label in the question, so "can you
# watch a movie?" never matches Screen watch (no "screen"),
# and "can you listen to me?" never matches Voice (no "voice").
# Label-only on purpose: matching on the explanation would fire
# on any two shared words and refuse things it can do.

_CAN_YOU = ("can you", "could you", "will you", "would you",
            "do you", "can it", "could it", "are you able to",
            "can wren", "could wren")

_STOPWORDS = frozenset((
    "the", "a", "an", "and", "or", "to", "of", "for", "in", "on",
    "at", "with", "is", "it", "its", "you", "your", "my", "me",
    "i", "can", "could", "will", "would", "do", "does", "please",
    "hey", "hi", "hello", "wren", "this", "that", "so", "right",
    "now",
))

_CAN_YOU_LEAD_IN_RE = re.compile(
    r"^(?:(?:hey|hi|hello)[ ,]+)?(?:wren[ ,]+)?"
    r"(?:please[ ,]+)?")


def _words(text):
    """Content words of a label or a question: lowercased,
    split on anything that is not a letter, stopwords dropped,
    plurals singularised by one trailing 's' (never 'ss')."""
    out = set()
    for raw in re.split(r"[^a-z]+", (text or "").lower()):
        if not raw or raw in _STOPWORDS or len(raw) < 2:
            continue
        if raw.endswith("s") and not raw.endswith("ss"):
            raw = raw[:-1]
        out.add(raw)
    return out


def _is_can_you_question(text):
    stripped = _CAN_YOU_LEAD_IN_RE.sub(
        "", re.sub(r"\s+", " ", (text or "").strip().lower()))
    return stripped.startswith(_CAN_YOU)


def match_off_switches(question, switches=None):
    """Every OFF switch the question asks about, in switch-list
    order. A switch matches only when every content word of its
    label is in the question. Never raises; a bad question or a
    missing list is no match, not a crash."""
    try:
        if not _is_can_you_question(question):
            return []
        qwords = _words(question)
        if not qwords:
            return []
        states = _live_switches(switches)
        found = []
        for entry in _switch_entries():
            key = entry["key"]
            # _live_switches fills missing keys from the shared
            # defaults, so a missing key is at its default, not
            # "off" — and when the list itself cannot be read
            # there are no entries to match anyway. But when the
            # defaults themselves could not be loaded, a missing
            # key is unknown, not off: never claim a capability
            # is off on the strength of a key we never saw.
            if key not in states:
                continue
            if states[key]:
                continue  # on — the brain can do it; fall through
            label_words = _words(entry["label"])
            if label_words and label_words <= qwords:
                found.append(entry)
        return found
    except Exception:
        return []
