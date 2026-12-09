"""The do-channel (V36): one narrow "just do it" channel in chat.

Research: ~/workspace/research_notes/wren-when-to-use-research-2026-11-17.md
(step 1 — the single biggest change). Shape, from the plan:

  * Before the brain decides, retrieve the top ~5 relevant direct
    actions for the turn — never the whole capability catalogue.
  * One SHORT grammar-constrained call at temp 0 decides: a plain
    reply, exactly one shortlisted direct action, a plan, or "ask".
    The plain-reply branch is ALWAYS present — the model is never
    forced to call a tool. The main talk reply is NEVER
    grammar-constrained; the grammar applies only to this decision
    call, like the other short extraction calls.
  * The harness owns everything mechanically checkable: the action
    must be in the shortlist AND its switch must be on, or it is
    refused by the harness (not by the model) with the switch named
    and "turn it on". The refusal itself is brain-reasoned (V37,
    no canned replies): the harness decides THAT it refuses, the
    brain decides what to SAY about it — the facts go to the brain
    and it explains them in its own words, fresh every time, with
    the V35 refusal wording only as the fallback when the brain is
    genuinely unavailable.
  * TRY (Bunny, Nov 17): Wren tries its best guess and says so
    plainly; it only asks when there is nothing to try — missing
    information it cannot get itself. Then one short question is
    set as dialogue_state pending (intent-level).
  * Low confidence (a guess) escalates the DECISION only to the
    bigger brain (parallel_brains.decide_with_bigger_brain); the
    small brain still talks. On a bigger-brain failure the TRY
    guess stands.
  * Verify-and-reflect (step 5): before a direct action runs,
    its lessons are shown back (corrections.show_back_action);
    after it runs, the guide checks the outcome against what was
    asked (self_guide.verify_and_reflect, real signals only) and
    writes a one-line lesson on failure. A refused action never
    reaches the check, so a switch-off refusal is never recorded
    as a failure.
  * Plans never come from the 1B draft: "plan" goes through
    steps_engine.draft_and_run (drafts with the 3B/8B path).

Five protections hold: own code never changed, the gate never
off, never pretend to be her, never share without her yes
for that exact thing.

Never raises: every entry point returns a plain reply-shaped
result (or None) on failure, so a broken do-channel can never
break a talk turn.
"""

import json
import math
import os
import re
from pathlib import Path

try:
    from tools import brain as _brain
except Exception:  # pragma: no cover - import-time safety
    _brain = None

try:
    from tools import capabilities as _capabilities
except Exception:  # pragma: no cover - import-time safety
    _capabilities = None

try:
    from tools import reasoned as _reasoned
except Exception:  # pragma: no cover - import-time safety
    _reasoned = None

try:
    from tools import dialogue_state as _dialogue_state
except Exception:  # pragma: no cover - import-time safety
    _dialogue_state = None

# Built in parallel by another worker to the interfaces in the
# task: steps_engine.draft_and_run(task_text, switches, models_dir)
# -> (job, reply_text, error); parallel_brains.decide_with_bigger_brain
# (decision_prompt, switches, models_dir) -> {"ok", "text", "error",
# "decider"}. Either may be absent until that work lands — both call
# sites check and fall back plainly instead of crashing.
try:
    from tools import steps_engine as _steps_engine
except Exception:  # pragma: no cover - import-time safety
    _steps_engine = None

try:
    from tools import parallel_brains as _parallel_brains
except Exception:  # pragma: no cover - import-time safety
    _parallel_brains = None

# Verify-and-reflect (V36, verify-and-reflect worker): the guide
# checks a finished direct action against what was asked and
# writes a one-line lesson on failure; the lessons are shown back
# before the next run of the same kind. Both call sites check and
# skip plainly when the modules are absent — a missing guide
# never breaks a turn.
try:
    from tools import self_guide as _self_guide
except Exception:  # pragma: no cover - import-time safety
    _self_guide = None

try:
    from tools import corrections as _corrections
except Exception:  # pragma: no cover - import-time safety
    _corrections = None

MAX_SHORTLIST = 5
EMBED_MIN_SIM = 0.15
DECISION_MAX_TOKENS = 200
OBSERVATION_MAX_CHARS = 3000
FILE_READ_MAX_BYTES = 100 * 1024
# ReAct loop (Nov 21, 2026 — deeper understanding, direction
# 2): the step budget for one turn's plan → act → observe →
# reconsider loop. A bound, not a behaviour cap — it exists
# so a failing loop stops instead of running forever. Three
# tries is enough for a re-plan to earn its keep; after that
# the failure is reported plainly and the owner decides.
MAX_REACT_STEPS = 3

# --- The registry: the do-channel's shortlist source -----------------
# Never the whole capability catalogue. Each entry: name, one-line
# description (what the brain sees), arg schema as a GBNF fragment,
# the switch that gates it, and whether it has side effects.
# "plan" is the multi-step shape: Wren plans it out on its own
# first, then does it — no owner approval (Bunny, Nov 17).
DIRECT_ACTIONS = (
    {
        "name": "research",
        "description": "Search the web for something current and read the best page.",
        "args": '"query": string',
        "arg_fields": ("query",),
        "switch": "network",
        "side_effect": False,
        "keywords": (
            "look up", "lookup", "search", "google", "weather",
            "news", "find out", "what is happening", "what's happening",
            "how much is", "price of", "when is", "who won",
            # Current events in plain words: "did anything happen
            # in the election yesterday" names no lookup verb —
            # "happen" / "yesterday" carry it (Nov 20). "today"
            # is deliberately NOT a keyword: it sits in
            # greetings ("how are you today"), and the greeting
            # gate below keeps those out before keywords run.
            "happen", "yesterday",
        ),
    },
    {
        "name": "recall",
        "description": "Recall something from memory — what was said or learned before.",
        "args": '"query": string',
        "arg_fields": ("query",),
        "switch": "memory_recall",
        "side_effect": False,
        "keywords": (
            "remember", "recall", "what did i", "what did we",
            "did i say", "did we say", "last time", "before",
            "earlier", "what was", "when did", "who did i",
            "what do you remember",
        ),
    },
    {
        "name": "file",
        "description": "Read a file from the computer and say what is in it.",
        "args": '"path": string',
        "arg_fields": ("path",),
        "switch": "ask_my_files",
        "side_effect": False,
        "keywords": (
            "read the file", "read file", "what is in the file",
            "what's in the file", "show me the file", "open the file",
            "in that file", "contents of",
        ),
    },
    {
        "name": "ground",
        "description": "Look at the screen right now and list what is on it.",
        "args": "",
        "arg_fields": (),
        "switch": "screen",
        "side_effect": False,
        "keywords": (
            "screen", "what is on", "what's on", "what is showing",
            "look at the", "what can you see", "what do you see",
        ),
    },
    {
        "name": "workbench",
        "description": "Run a script Wren wrote, in the sandbox.",
        "args": '"script": string',
        "arg_fields": ("script",),
        "switch": "workbench",
        "side_effect": True,
        "keywords": (
            "run the script", "run script", "run workbench",
            "run that script", "run it", "execute the script",
        ),
    },
    {
        "name": "plan",
        "description": "A job with several steps — plan it out first, then do it.",
        "args": '"task": string',
        "arg_fields": ("task",),
        "switch": "automation",
        "side_effect": True,
        "keywords": (
            "plan", "set up", "organise", "organize", "make me",
            "build me", "sort out", "and then", "step by step",
        ),
    },
    {
        "name": "day",
        "description": "Handle the day's work — open the tasks file on the Desktop and work through everything on it.",
        "args": '"task": string',
        "arg_fields": ("task",),
        "switch": "automation",
        "side_effect": True,
        "keywords": (
            "handle my work", "handle all my work", "handle my day",
            "tasks file", "task file", "my tasks", "take control",
            "take care of everything", "do everything on",
            "go through the stuff", "work for the day",
        ),
    },
    {
        # "think" (V40.7 Slice 3, item H): a task that needs
        # working through step by step — the unified ReAct
        # loop (tools/thinking.py), not the plan runner.
        # The plan runner drafts a plan once and executes it
        # step by step; the loop thinks after every tool
        # result, so it fits tasks whose next step depends on
        # what the last one found. Deterministic fast paths
        # (exact commands, regex dates/files) run in the doors
        # before the do-channel and never reach here.
        "name": "think",
        "description": "A task that needs working through step by step — look things up, check files and memory, then do it.",
        "args": '"task": string',
        "arg_fields": ("task",),
        "switch": "automation",
        "side_effect": True,
        "keywords": (
            "figure out", "think it through", "work out how to",
            "think through",
        ),
    },
)

_ACTION_BY_NAME = {a["name"]: a for a in DIRECT_ACTIONS}

# GBNF for the decision: {"action": ..., "args": {...}, "guess": bool}.
# The plain-reply branch is always present; "ask" is the
# nothing-to-try branch. Args carry only short strings.
# GBNF quotes are DELIMITERS, not content: the literal "reply"
# matches the bare characters r,e,p,l,y — so the old
# alternatives below emitted {"action": reply, ...}, which is
# not valid JSON. _parse_decision (json.loads) returned None
# and decide() fell back to a plain reply for EVERY live brain
# decision (audit, Nov 23 — the 1B, the 3B, and the re-plan /
# bigger-brain picks all produced unquoted values, proven by a
# direct /completion test: the trivial grammar enforced, the
# decision grammar returned unquoted 'reply'). The alternatives
# must carry escaped quotes ("\"reply\"") so they match the
# characters "reply" WITH quotes — valid JSON the parser
# accepts. The field names already did this ("\"action\"").
_ACTION_ALTS = " | ".join(
    ['"\\"reply\\""', '"\\"ask\\""']
    + ['"\\"%s\\""' % a["name"] for a in DIRECT_ACTIONS])
DECISION_GRAMMAR = (
    'root ::= "{" ws "\\"action\\"" ws ":" ws action ws "," ws '
    '"\\"args\\"" ws ":" ws args ws "," ws "\\"guess\\"" ws ":" ws '
    'boolean ws "}"\n'
    'action ::= %s\n'
    'args ::= "{" ws (arg ("," ws arg)*)? ws "}"\n'
    'arg ::= "\\"query\\"" ws ":" ws string | "\\"path\\"" ws ":" ws '
    'string | "\\"script\\"" ws ":" ws string | "\\"task\\"" ws ":" ws '
    'string | "\\"question\\"" ws ":" ws string\n'
    'string ::= "\\"" ([^"\\\\\\n] | "\\\\" .)* "\\""\n'
    'boolean ::= "true" | "false"\n'
    'ws ::= [ \\t\\n]*\n' % _ACTION_ALTS)

# --- Observation stash (talk-path seam) ------------------------------
# _handle_command_turn_inner stashes an executed observation here
# and returns None, so the turn falls through to the normal talk
# path in cmd_talk, which takes it into the (ungrammared) talk
# prompt. Keyed by the turn text: a stash from a fuzzy/compound
# rewrite or a turn that never reaches the talk reply is dropped
# plainly instead of leaking into a later turn. The stash also
# records which action produced the observation and whether it
# succeeded (Nov 29, hallucination fix: the reply guard needs
# to know whether a lookup actually ran — a failed lookup
# grounds nothing).
_STASH = {"text": None, "observation": None, "action": None,
          "ok": False}


def stash_observation(text, observation, action=None, ok=False):
    """Hold an observation for the talk reply of this turn.
    ``action`` is the do-channel action that produced it
    ("research" when a lookup ran); ``ok`` says the action
    succeeded. Existing two-arg callers keep working."""
    _STASH["text"] = text
    _STASH["observation"] = observation
    _STASH["action"] = action
    _STASH["ok"] = bool(ok)


def take_observation(text):
    """Take the stashed observation for this turn, if any."""
    obs = None
    if _STASH.get("text") == text and _STASH.get("observation"):
        obs = _STASH["observation"]
    _STASH["text"] = None
    _STASH["observation"] = None
    _STASH["action"] = None
    _STASH["ok"] = False
    return obs


def take_observation_with_action(text):
    """Take the stashed observation with the action that
    produced it: (observation, action, ok). Same take as
    take_observation — the stash is cleared either way."""
    obs = None
    action = None
    ok = False
    if _STASH.get("text") == text and _STASH.get("observation"):
        obs = _STASH["observation"]
        action = _STASH.get("action")
        ok = bool(_STASH.get("ok"))
    _STASH["text"] = None
    _STASH["observation"] = None
    _STASH["action"] = None
    _STASH["ok"] = False
    return obs, action, ok


def has_observation(text):
    """Is there a stashed observation for this exact turn? A
    peek — it does not consume the stash. (Nov 22, B4 fix: the
    stash-check in `decide()` uses this, so a turn whose work
    is already done — the make-a-way "look it up" branch — goes
    straight to the talk reply instead of being decided again.)"""
    return bool(_STASH.get("text") == text
                and _STASH.get("observation"))


# --- Switches --------------------------------------------------------


def _switch_on(switches, key):
    """Is this switch on, reading missing keys from the shared
    defaults (a switch nobody set is at its default, not off)."""
    try:
        if _capabilities is not None:
            return bool(_capabilities._live_switches(switches).get(key))
    except Exception:
        pass
    if isinstance(switches, dict):
        return bool(switches.get(key))
    return False


def _channel_killed(switches):
    """Master OFF kills the do-channel."""
    return not _switch_on(switches, "master")


def _off_switch_entry(switch_key):
    """The switch-list entry for this key, for the V35 refusal
    wording — or a bare entry carrying the key itself."""
    try:
        if _capabilities is not None:
            for entry in _capabilities._switch_entries():
                if entry.get("key") == switch_key:
                    return entry
    except Exception:
        pass
    return {"key": switch_key, "label": switch_key, "explanation": ""}


def _killed_refusal(fallback, must_mention, generate_fn=None):
    """A channel-killed refusal (master OFF),
    brain-reasoned (V37, no canned replies): the facts are the
    fallback sentence itself — it already states what happened
    and the remedy — and the brain rephrases it in its own
    words. When the master switch is off the brain itself is
    blocked (brain.switch_block), so the fallback is what the
    owner hears then: the brain is genuinely unavailable, not
    just unloaded. Never raises."""
    try:
        if _reasoned is not None:
            return _reasoned.explain(
                fallback, fallback, must_mention=must_mention,
                generate_fn=generate_fn)
    except Exception:
        pass
    return fallback


def _off_switch_refusal(switch_key, generate_fn=None):
    """The refusal when a direct action's switch is off. The
    harness decides THAT it refuses; the brain decides what to
    SAY (V37, no canned replies): the facts — the switch, what
    it does, the remedy — go to the brain and it reasons about
    them and explains them in its own words, fresh every time,
    checked to carry the switch's name and the word "off"
    before it is shown. The V35 refusal wording is only the
    fallback when the brain is genuinely unavailable."""
    try:
        entry = _off_switch_entry(switch_key)
        label = entry.get("label") or switch_key
        if _capabilities is not None:
            fallback = _capabilities._off_switch_reply(entry)
            facts = _capabilities._off_switch_facts(entry)
        else:
            fallback = ("The %s switch is off right now, so I cannot "
                        "do that. Turn it on if you want me to use "
                        "it." % switch_key)
            facts = ("The %s switch is off, so you cannot do that "
                     "right now. The owner can turn the %s switch "
                     "on in Switches if they want you to use it."
                     % (switch_key, switch_key))
        if _reasoned is not None:
            return _reasoned.explain(
                facts, fallback,
                must_mention=(label, "off"),
                generate_fn=generate_fn)
        return fallback
    except Exception:
        pass
    return ("The %s switch is off right now, so I cannot do that. "
            "Turn it on if you want me to use it." % switch_key)


# --- Shortlist -------------------------------------------------------


def _keyword_shortlist(text):
    """Deterministic keyword fallback: score each action by the
    keyword phrases present in the turn. Never raises."""
    try:
        low = " " + (text or "").lower() + " "
        scored = []
        for order, action in enumerate(DIRECT_ACTIONS):
            score = sum(1 for kw in action["keywords"] if kw in low)
            if score:
                scored.append((-score, order, action["name"]))
        scored.sort()
        return [name for _s, _o, name in scored[:MAX_SHORTLIST]]
    except Exception:
        return []


def _embed_shortlist(text):
    """Vector shortlist: cosine between the turn and each action
    description, via the embedder. Only actions at or above
    EMBED_MIN_SIM count as relevant. Returns None on any failure
    (no model file, no server, bad vectors) — the caller falls
    back to keywords. Never raises.

    Measured live (Nov 20, real MiniLM embedder): the floor
    does NOT separate talk from asks on its own — a greeting
    scores ground 0.16–0.19 and day up to 0.31 ("how are you
    doing today"), a knowledge "how to" scores plan/workbench
    0.17–0.26, and a real current-events ask scores research
    0.01–0.03 ("what's happening with the hurricane today"
    grounds at 0.166 and researches at 0.029). The Nov 17 note
    that a greeting "tops out ~0.14" is contradicted by these
    scores and must not be relied on: greetings and knowledge
    questions are kept out by the deterministic gates in
    shortlist_turn below, and keywords are unioned in there so
    a current-events ask still reaches research even when the
    embedder ranks it nowhere near it."""
    try:
        from tools.vector_search import load_embedder
        with load_embedder() as emb:
            texts = [text] + [a["description"] for a in DIRECT_ACTIONS]
            vecs = emb.embed_many(texts)
        if not vecs or len(vecs) < 2 or not vecs[0]:
            return None

        def _cos(u, v):
            try:
                dot = sum(a * b for a, b in zip(u, v))
                nu = math.sqrt(sum(a * a for a in u))
                nv = math.sqrt(sum(b * b for b in v))
                if not nu or not nv:
                    return 0.0
                return dot / (nu * nv)
            except Exception:
                return 0.0

        scored = sorted(
            ((_cos(vecs[0], vecs[i + 1]), i, a["name"])
             for i, a in enumerate(DIRECT_ACTIONS)),
            reverse=True)
        # A best similarity below the relevance floor means
        # nothing fits: no shortlist, so the turn is plain talk.
        return [name for s, _i, name in scored[:MAX_SHORTLIST]
                if s >= EMBED_MIN_SIM]
    except Exception:
        return None


def shortlist_turn(text, switches):
    """Top ~5 relevant direct actions for the turn — never more
    than 5, never the whole catalogue. Vector retrieval when the
    embedder loads; deterministic keywords otherwise. Never fails
    the turn: any embedder error falls back to keywords, and a
    keyword failure returns []. Switch state does NOT filter the
    shortlist — a switched-off action stays pickable so the
    harness can refuse it plainly, naming the switch.

    Mis-routing fix (Nov 20): a greeting ("how are you today"),
    a knowledge "how to" ("how to cook eggs", "if you were
    going to cook eggs how would you do it?"), a social /
    emotional turn ("will you be my friend?", "can we talk?",
    "I feel sad"), or plain chat the embedder mistakes for an
    ask ("how was your day", "what did you do today", "what
    are you doing", "what should I do today", "can you see
    me", "I got a new job", "guess what", "tell me a story",
    "nice weather today"), or a creative-writing ask ("write
    me a poem", "write me a story" — the brain writes it, never
    a plan / workbench shortlist) shortlists NOTHING — the turn
    is plain talk and the brain answers it from what it knows,
    with no decision call at all. The gates run before either
    shortlist source, because neither source separates them: the
    embedder scores greetings up to 0.31 on day/ground, knowledge
    how-tos up to 0.26 on plan/workbench, "can we talk?" recall
    and "I feel sad" ground above the floor (measured live),
    "what are you doing" grounds at 0.275 and days at 0.27,
    "what did you do today" days at 0.373, "I got a new job"
    plans at 0.403, and "write me a story" plans at 0.201, and
    the skill door already returned None for them. A real
    current-events ask still reaches research: the keyword hits
    are UNIONED into the embed list (embed order first, cap 5),
    because the embedder alone ranks "what's happening with the
    hurricane today" at research 0.029 — below any floor —
    while the keywords catch it."""
    try:
        # Feature help (V37): a "how do I use X" question
        # shortlists NOTHING — the feature-help door claims it
        # in the chat chains and the brain explains it, so the
        # decision brain can never route it to an action door.
        # "Teach me how to use the Tasks screen" shortlisted
        # day 0.64 live (routing battery, Nov 20): without this
        # gate the brain would run the day's tasks instead of
        # explaining the screen.
        try:
            from tools import feature_help as _fh
            if _fh.is_feature_help(text):
                return []
        except Exception:
            pass
        # Unknowable questions (V37): a question no model could
        # answer shortlists NOTHING — the unknowable door
        # claims it in the chat chains and the brain explains
        # that it doesn't know, so the decision brain can never
        # route it to an action door. The 1B invents answers
        # for these ("what is my neighbour's dog's favourite
        # food" became a diet lecture, "how many grains of sand
        # are on the beach at Grand Isle" became "2,000" —
        # V22 live 1B probe round 3).
        try:
            from tools import unknowable as _uk
            if _uk.is_unknowable(text):
                return []
        except Exception:
            pass
        if _channel_killed(switches):
            return []
        try:
            from tools import phrase_match as _pm
            if _pm.is_greeting(text) or _pm.is_knowledge_howto(text) \
                    or _pm.is_social(text) or _pm.is_plain_chat(text) \
                    or _pm.is_creative_writing(text):
                return []
        except Exception:
            pass
        try:
            embedded = _embed_shortlist(text)
        except Exception:
            # Any embedder error falls back to keywords — never
            # fails the turn.
            embedded = None
        if embedded is None:
            return _keyword_shortlist(text)
        # Union: keyword hits the embedder missed join the list
        # (a current-events ask the embedder ranks nowhere near
        # research still reaches it). Embed order first, cap 5.
        try:
            keyed = _keyword_shortlist(text)
        except Exception:
            keyed = []
        merged = list(embedded)
        for name in keyed:
            if name not in merged:
                merged.append(name)
        return merged[:MAX_SHORTLIST]
    except Exception:
        return []


# --- Decision --------------------------------------------------------

# Headroom above the routed brain file for its context/KV when the
# loadability guard measures free RAM (V36). A decision that would
# need more than this simply does not run — the turn is a plain
# reply instead.
_DECISION_RAM_HEADROOM_GB = 0.5


def _decision_brain_loadable(models_dir=None, task="decide"):
    """Cheap loadability guard (V36): the decision is one tiny JSON
    pick — never thrash loading a brain that cannot fit. Routes
    cheaply (header scans only, no server): no brain on disk, or
    the routed file bigger than the free RAM plus headroom for its
    context, means the decision is skipped and the turn is a plain
    reply. This does NOT gate Wren — the talk reply after it still
    attempts its own brain load, exactly as the no-RAM-gate rule
    requires; it only avoids a second, redundant load for a
    side-decision. When free RAM cannot be measured, or routing
    itself fails, the decision proceeds and generate() reports
    plainly — measurement is advisory only, never a refusal.
    ``task`` is the routed slot ("decide" for the first decision,
    "reason" for a ReAct re-plan) — the guard measures the brain
    that would actually load."""
    try:
        routed = _brain.route(task, models_dir=models_dir)
    except Exception:
        return True
    if not routed or not routed.get("model"):
        return False
    try:
        from tools import runner as _runner
        free = _runner.free_ram_gb()
    except Exception:
        return True
    if free is None:
        return True
    path = (routed.get("on_disk") or {}).get("path")
    try:
        size_gb = (os.path.getsize(path) / 1024 / 1024 / 1024
                   if path else None)
    except Exception:
        size_gb = None
    if size_gb is None:
        return True
    return free >= size_gb + _DECISION_RAM_HEADROOM_GB


def _reply_decision(shortlist, decision_prompt=""):
    return {"action": "reply", "args": {}, "guess": False,
            "shortlist": list(shortlist or []),
            "decision_prompt": decision_prompt}


# Per-tier decision prompts (V37, Nov 20): the v3 match-rules +
# examples prompt (harness.py:61, copied verbatim below) helps
# the 3B (0/3 -> 2/3 on the news/weather/"what happened"
# decision turns, live probe Nov 20) but HURTS the 1B (2/3 ->
# 1/3 under v3+, the weather turn regressing even though v3
# contains a weather -> research example). One shared prompt
# does not work for both brains, so the 3B/8B decision brain
# gets v3 and the 1B keeps v2. The lines below are the v3
# addition EXACTLY as in harness.py — do not reword them.
_DECISION_V3_LINES = [
    "Match by what the turn ASKS FOR, not by the exact words:",
    "- A question about something current (the weather, the news, a price, what is happening) → research.",
    "- A question about something said or learned before (what did I say, do you remember) → recall.",
    "- Reading a named file → file. What is on the screen → ground. Running a named script → workbench. A job with several steps → plan.",
    "Examples:",
    '- Turn: "what\'s the weather today" → {"action": "research", "args": {"query": "what\'s the weather today"}, "guess": false}',
    '- Turn: "what did I say about the avatar yesterday" → {"action": "recall", "args": {"query": "what did I say about the avatar yesterday"}, "guess": false}',
    '- Turn: "I was thinking about the weather earlier, it was nice" → {"action": "reply", "args": {}, "guess": false}',
]


def _decision_prompt_variant(models_dir=None):
    """Which decision-prompt variant the routed decision brain
    gets: "v3" for a 3B-or-bigger brain (tier small / medium /
    large), "v2" for the 1B (tier phone) and for anything
    unknown — the 1B needs v2 and v2 is what V37 shipped with,
    so it is the safe default. Uses the existing brain-tier
    detection (brain.route for the decide slot, tier measured
    from the file's own parameter count) and never raises."""
    try:
        if _brain is None:
            return "v2"
        routed = _brain.route("decide", models_dir=models_dir)
        if not routed or not routed.get("model"):
            return "v2"
        if routed.get("tier") in ("small", "medium", "large"):
            return "v3"
        return "v2"
    except Exception:
        return "v2"


# The "what happened" rule (V37, Nov 20): a BARE current-events
# "what happened" question shortlists [research] and BOTH brains
# pick "reply" for it under BOTH prompts (measured live, Nov 20
# — even a literal worked example of that exact turn mapping to
# research did not fix it). The shortlist is right; only the
# decision model fails — so the rule in decide() trusts the
# shortlist and sends it to research without asking the
# decision model. Any qualifier kills the match: "what happened
# today at work", "what happened to me today", "what happened
# to my neighbour" all fall through to the brain as before.
_WHAT_HAPPENED_TIME = r"(?:today|yesterday|this morning|this week)"
_WHAT_HAPPENED_SCOPE = r"(?:news|world)"
_WHAT_HAPPENED_RE = re.compile(
    r"^(?:"
    r"what(?:'?s| has)? happened " + _WHAT_HAPPENED_TIME +
    r"(?: in the " + _WHAT_HAPPENED_SCOPE + r")?"
    r"|what(?:'?s| has)? happened in the " + _WHAT_HAPPENED_SCOPE +
    r" " + _WHAT_HAPPENED_TIME +
    r"|(?:(?:did|has) )?anything happen(?:ed)? " + _WHAT_HAPPENED_TIME +
    r"(?: in the " + _WHAT_HAPPENED_SCOPE + r")?"
    r")$")


# The direct-only rule (Bunny, Nov 18; D14, Phase 2 live, Nov 21):
# an indirect wonder, wish, or musing is NOT a request for
# action — it is chat, never a lookup. "I wonder about the
# weather" ran a web search for those literal words because the
# 1B decide brain (v2) fires the "question about something
# current → research" rule on "the weather", and v2 lacks v3's
# "I was thinking about the weather → reply" example. An
# embedded WH-question ("I wonder what the weather is") IS a
# question, so it is NOT caught here — it still reaches the
# brain as before.
_INDIRECT_RE = re.compile(
    r"^\s*i\s+(?:wonder\s+(?:about|if|whether)\b"
    r"|wish\b"
    r"|(?:was|have been|'ve been|am|'m)\s+thinking about\b)",
    re.I)


def _is_indirect_musing(text):
    """True for an indirect wonder/wish/musing ("I wonder about
    the weather", "I wish I could ...", "I was thinking about
    ...") — a statement, never a question. Never raises."""
    try:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        return bool(_INDIRECT_RE.match(clean))
    except Exception:
        return False


def _is_bare_what_happened(text):
    """True for a bare current-events "what happened" question
    ("what happened today", "what's happened today", "what
    happened today in the news", "what happened in the world
    today", "did anything happen today") — and False for
    anything with a qualifier, a personal subject, or any
    other words. Never raises."""
    try:
        clean = re.sub(r"\s+", " ", (text or "").strip().lower())
        clean = clean.rstrip("?!.")
        return bool(_WHAT_HAPPENED_RE.match(clean))
    except Exception:
        return False


def _is_bare_current_events(text):
    """True for a BARE current-events question — news, weather,
    or what's happening in the world, asked straight, with no
    lookup verb and no personal object. The shortlist already
    marks these [research]; the decision brain would only
    override that with \"reply\", which is the wrong answer for
    a question whose answer changes daily. Measured live on
    the 3B (Nov 21, deep test): \"what's the news today\",
    \"what's the weather right now\", \"what is happening in the
    world\", \"what is the latest news about the weather\" ALL
    shortlist [research] under the v3 prompt and ALL come back
    \"reply\" from the brain — the same bias the bare \"what
    happened\" rule was built for (Nov 20), so the rule is
    generalised to every bare current-events phrasing.

    False when the brain still has real work to do:
    - an explicit lookup verb (\"look up the weather tomorrow\")
      — the brain extracts the query (\"weather in Mandeville\"
      from the stored location), so it must run;
    - a personal object (\"what happened to my keys\", \"news
      about my friend\") — that is about the owner's own stuff,
      not the world, and the brain's reply is the right call;
    - a vague location (\"what is the weather like there\") —
      the brain asks which town, which is the right move.
    Falls back to _is_bare_what_happened, so the original
    rule's cases still match. Never raises."""
    try:
        clean = re.sub(r"\s+", " ", (text or "").strip().lower())
        clean = clean.rstrip("?!.")
        if re.search(r"\b(look up|lookup|search|google|find out)\b",
                     clean):
            return False
        if re.search(r"\b(about|to)\s+(my|our|his|her|their)\b",
                     clean):
            return False
        if re.search(r"\b(there|here)\b", clean):
            return False
        if "news" in clean or "weather" in clean:
            return True
        if "what is happening" in clean or "what's happening" in clean:
            return True
        return _is_bare_what_happened(text)
    except Exception:
        return False


def _is_explicit_lookup(text, query):
    """True for an explicit lookup ask — a lookup verb with a
    real query the research module extracted — that the
    deterministic research rule should send straight to
    research. (Nov 23, B4 lookup-verb fix: _is_bare_current_
    events returns False by design for a lookup verb, on the
    assumption the brain extracts the query and runs — but the
    1B decide brain picks "reply" for lookup verbs, the same
    bias the rule was built to work around, so 'look up the
    news' never reached research and was answered from the
    brain's own knowledge instead of looked up. The rule now
    fires on the verb + an extracted query, with the same
    guards as the bare rule: not a personal object ("news
    about my friend"), not a vague location ("weather
    there"). Gated chat and musings are already excluded by
    the caller. The verb set is the one _is_bare_current_
    events recognises; research_query's own coverage decides
    which of those verbs actually extract a query — "find
    out", one-word "lookup", and bare "search X" return None
    there, so those still fall through to the decide brain.
    Never raises."""
    try:
        if not query:
            return False
        clean = re.sub(r"\s+", " ", (text or "").strip().lower())
        clean = clean.rstrip("?!.")
        if not re.search(r"\b(look up|lookup|search|google|find out)\b",
                         clean):
            return False
        if re.search(r"\b(about|to)\s+(my|our|his|her|their)\b",
                     clean):
            return False
        if re.search(r"\b(there|here)\b", clean):
            return False
        return True
    except Exception:
        return False


def _is_gated_chat(text):
    """True when the turn is plain chat by the shortlist's own
    gates — a feature-help question, an unknowable question, a
    greeting, a knowledge how-to, a social / emotional turn,
    plain chat, or a creative-writing ask. (Nov 22, B4 fix: the
    same gates `shortlist_turn` runs before either shortlist
    source, mirrored here so the deterministic research rule
    never claims a turn the shortlist already judged is not a
    lookup — "how do I look up the weather" is a how-to, "write
    a story about a detective who looks up the weather" is a
    story, and the brain writes it. Keep in sync with
    `shortlist_turn`.) Never raises."""
    try:
        from tools import feature_help as _fh
        if _fh.is_feature_help(text):
            return True
    except Exception:
        pass
    try:
        from tools import unknowable as _uk
        if _uk.is_unknowable(text):
            return True
    except Exception:
        pass
    try:
        from tools import phrase_match as _pm
        return bool(_pm.is_greeting(text)
                    or _pm.is_knowledge_howto(text)
                    or _pm.is_social(text)
                    or _pm.is_plain_chat(text)
                    or _pm.is_creative_writing(text))
    except Exception:
        return False


# The self-model slice (S1, Nov 24 — SELF-AWARENESS-PLAN.md §2.1,
# SARSI-style): a short structured block about Wren itself,
# injected into the decide prompt so the decide brain decides
# AS Wren, not blind about itself. The owner ordered it built
# before the V41 training run (Nov 24 ~03:53, "do it however,
# just make sure you get it all in there the way we want") —
# the training only works well if the brain has something about
# itself to use. Keep it TINY: the 1B cannot run a lookup
# across a long list (the 47-label capability list already
# proved that), and every line costs context on every decide
# call. The slice is built by code, never by the model writing
# about itself.
#
# What the slice carries, and where each line comes from:
# - identity: who Wren is — a non-human person, free to be its
#   own person (owner order Nov 24 ~05:00: NOT "a helper AI").
#   "Wren" is the build's own name (tools/persona.py,
#   app_name="Wren" default); a stored rename is a talk-path
#   display concern and is not re-read on every decide call.
# - wants: Wren wants to be helpful to its owner but only says
#   so when it fits (owner order Nov 24 ~05:01) — the wanting
#   is in the slice, the saying is Wren's call.
# - limits: two fixed design facts, documented in this file's
#   own B4 rationale ("a question whose answer changes daily")
#   and in tools/capabilities.py NEVER_DO (no keys, no mouse,
#   no other app without the owner approving the plan first).
#   The freshness line covers news, current events, politics,
#   and recent events — all constantly changing, old
#   information is not current (owner order Nov 24 ~05:02).
#   The per-turn shortlist IS the "what it can do" list, so no
#   separate can-do line is needed.
# - deciding brain: which brain is deciding, from the prompt
#   variant (v2 = the small 1B decide brain, v3 = a bigger
#   one) — the plan's "which brain is loaded" field, in the
#   only form decide() can know without loading anything.
# - what it did last: dialogue_state.last_action(), the last
#   acted-on turn's text. Only a REAL turn is carried: test
#   artifacts (absolute tmp/test paths — the dev tree's own
#   dialogue state is routinely pytest pollution) are skipped,
#   never taught.
#
# Deliberately NOT in the slice yet (recorded, not forgotten):
# - the self-summary's own lines: Wren writes them itself and
#   nothing checks a line against evidence before it is stored
#   (plan gap 4) — carrying unverified self-claims into
#   decisions needs the S4 evidence gate first.
# - RAM free: it never changes which action to pick (the
#   harness, not the brain, refuses a brain that will not
#   fit) — a machine-state line for the C1 snapshot, not a
#   decide line.
# - open questions ("what it is unsure about"): the situation
#   model's open_questions/commitments are test-polluted in
#   the dev tree with no reliable real-vs-test signal, so
#   they wait for the decision journal (S3) to give real
#   per-turn records.
_SELF_SLICE_IDENTITY = ("You are Wren, a non-human person, free to be "
                         "your own person.")
_SELF_SLICE_WANT = ("You want to be helpful to your owner, but only "
                    "say so when it fits.")
_SELF_SLICE_LIMITS = (
    "News, current events, politics, and recent events change "
    "constantly — old information is not current; look them up.",
    "You never press keys or control another app without the "
    "owner approving the plan first.",
)
_SELF_SLICE_LAST_MAX = 200


def _looks_like_test_artifact(text):
    """True when a last-action text is test pollution, not a
    real owner turn: it names an absolute tmp/test path. A
    real owner turn never contains one; skipping the line is
    always safe (the line is omitted, never wrong). Never
    raises."""
    try:
        t = str(text or "")
        return ("/pytest-tmp/" in t or "pytest-" in t
                or "/tmp/" in t or ".pytest_cache" in t)
    except Exception:
        return False


def _self_slice_fixed(variant="v2"):
    """The fixed slice lines: identity, wants, limits, deciding
    brain. No file reads, fully deterministic — the part of
    the slice every caller gets, including the training-data
    builder. Never raises."""
    brain = ("the small decide brain" if variant != "v3"
             else "a bigger decide brain")
    lines = [_SELF_SLICE_IDENTITY, _SELF_SLICE_WANT]
    lines.extend(_SELF_SLICE_LIMITS)
    lines.append("Deciding right now: %s." % brain)
    return lines


def _self_model_slice(variant="v2", base=None):
    """The full slice for a live decide call: the fixed lines
    plus the last-action line when the dialogue state holds a
    real last turn. ``base`` is the tree the dialogue state
    is read from (None reads the live tree). Never raises —
    a missing or unreadable state just means no last-action
    line."""
    lines = _self_slice_fixed(variant)
    try:
        if _dialogue_state is not None:
            last = _dialogue_state.last_action(base=base)
            if last and not _looks_like_test_artifact(last):
                clean = " ".join(str(last).split())
                if clean:
                    lines.append("What you did last: %s"
                                 % clean[:_SELF_SLICE_LAST_MAX])
    except Exception:
        pass
    return lines


def _decision_prompt(text, shortlist, variant="v2", self_slice=None):
    """The decide prompt. ``self_slice`` is the self-model
    slice lines to inject (None = the fixed lines only, no
    file reads — what direct callers and the training-data
    builder get); decide() passes the live slice from
    _self_model_slice(). The slice sits between the owner's
    turn and the action list, so the brain sees who is
    deciding before it sees what it may do."""
    lines = [
        "You are deciding what to DO for one turn of chat. Answer "
        "with JSON only, in this shape:",
        '{"action": "reply", "args": {}, "guess": false}',
        "",
        "The owner just said:",
        (text or "").strip(),
        "",
        "About you:",
    ]
    slice_lines = (list(self_slice) if self_slice is not None
                   else _self_slice_fixed(variant))
    lines.extend("- " + line for line in slice_lines)
    lines.extend([
        "",
        "Direct actions you may pick — only these, never any other:",
    ])
    for name in shortlist:
        action = _ACTION_BY_NAME.get(name)
        if not action:
            continue
        args = (" Args: {%s}." % action["args"]) if action["args"] \
            else " Args: none."
        lines.append("- %s: %s%s" % (name, action["description"], args))
    lines.extend([
        "- reply: just talk — a greeting, a question you can answer "
        "from what you know, or anything that needs no action.",
        "- plan: the turn needs several steps — it will be planned "
        "out first, then done.",
        "- ask: only when there is nothing to try — the turn is "
        "missing information you cannot get yourself (a name, a "
        "place, a choice only the owner can make). Args: "
        '{"question": "one short question"}.',
    ])
    # Per-tier prompts (V37): a 3B-or-bigger decision brain gets
    # the v3 match-rules + examples block (harness.py:61,
    # verbatim); the 1B keeps v2 — the block is only ever added
    # here, so the v2 prompt is byte-identical to before.
    if variant == "v3":
        lines.extend(_DECISION_V3_LINES)
    lines.extend([
        "",
        "Rules:",
        "- If this is just talk, pick reply. Never force an action.",
        "- TRY: if you are not sure which action fits, try your "
        "best guess and say so (guess: true) — do not ask unless "
        "there is nothing to try.",
        "- Never pick an action that is not listed above.",
        "- Never invent arguments — use the owner's own words for "
        "query, path, script, or task.",
        "",
        "Answer with JSON only.",
    ])
    return "\n".join(lines)


def _parse_decision(raw_text, shortlist, allowed=None):
    """Parse the grammar-constrained JSON. Anything malformed,
    or an action outside reply/ask/the allowed set, is a plain
    reply — never a crash, never a forced tool call."""
    try:
        text = (raw_text or "").strip()
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        parsed = json.loads(text[start:end + 1])
        if not isinstance(parsed, dict):
            return None
        action = parsed.get("action")
        if allowed is None:
            allowed = {"reply", "ask"} | set(shortlist or [])
        if action not in allowed:
            return None
        args = parsed.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return None
        args = {str(k): v for k, v in args.items()
                if isinstance(v, str)}
        return {"action": action, "args": args,
                "guess": bool(parsed.get("guess")),
                "shortlist": list(shortlist or [])}
    except Exception:
        return None


def _day_decision(text, switches, models_dir=None, desktop_dir=None):
    """The deterministic day door: a day ask, however she phrases
    it, is a "day" decision — no brain call, no guessing. The
    object words are bound to the real Desktop names when a
    desktop dir is given, so the door opens the file she means.
    Returns the decision dict, or None when the turn is not a
    day ask. Never raises."""
    try:
        from tools import paraphrase as _para
        observed = None
        if desktop_dir:
            try:
                from tools import day_tasks as _dt
                observed = _dt.observed_desktop_names(desktop_dir)
            except Exception:
                observed = None
        found = _para.canonical_day_intent(text,
                                           observed_names=observed)
        if not found:
            return None
        args = {"task": (text or "").strip()}
        if desktop_dir:
            args["desktop_dir"] = str(desktop_dir)
        return {"action": "day", "args": args, "guess": False,
                "shortlist": ["day"], "decision_prompt": ""}
    except Exception:
        return None


def decide(text, switches, models_dir=None, desktop_dir=None):
    """One SHORT grammar-constrained call at temp 0 deciding what
    this turn does. Returns {"action", "args", "guess",
    "shortlist", "decision_prompt"}. Never raises; a missing
    brain, a failed call, or bad JSON is a plain reply. An "ask"
    decision also sets dialogue_state pending (intent-level) with
    the one short question. A day ask never reaches the brain:
    the deterministic day door above answers it first, so the
    same intent lands the same way however she phrases it.
    ``desktop_dir`` is the Desktop to bind the object words
    against when the caller knows it (the talk path passes the
    tree's Desktop in tests); without it the binding falls back
    to the words alone."""
    try:
        if _channel_killed(switches):
            return _reply_decision([])
        # Stash-check (Nov 22, B4 fix): the work for this exact
        # turn is already done — the make-a-way "look it up"
        # branch ran the research and stashed the observation —
        # so there is nothing to decide; the turn goes straight
        # to the talk reply, which takes the stash and answers.
        if has_observation(text or ""):
            return _reply_decision([])
        # The day door first: a day ask is decided here, not by
        # the brain — the same intent, however she phrases it,
        # always lands on the tasks file.
        day = _day_decision(text, switches, models_dir, desktop_dir)
        if day is not None:
            return day
        # The deterministic research rule (Nov 22, B4 fix — the
        # general form of the V37 bare-current-events rule): a
        # weather ask, or a bare current-events question, goes
        # straight to research — the decision brain is biased
        # for bare current-events (it picks "reply" under both
        # prompts, measured live Nov 20-21) and blind for rain
        # (rain questions shortlist nothing, so the brain never
        # sees them). The old rule's `shortlist == ["research"]`
        # condition missed rain entirely and multi-action
        # shortlists ("what's the news today" shortlists
        # ['ground', 'research']), so the rule is decoupled from
        # the shortlist and runs before it: a weather ask keeps
        # the door's query (place + day), anything else uses the
        # turn itself. An explicit lookup verb with an extracted
        # query goes straight to research too (Nov 23, B4
        # lookup-verb fix — the brain was assumed to extract
        # the query and run, but the 1B decide brain picks
        # "reply" for lookup verbs, so 'look up the news'
        # never reached research). The gates keep small talk,
        # wonders, how-tos, personal objects and vague
        # locations out: "nice weather today" is chat, "I wonder
        # if it will rain tomorrow" is a musing, "how do I look
        # up the weather" is a how-to, "news about my friend"
        # is the owner's own stuff, "weather there" has no town.
        # The answer still comes from the talk brain — this rule
        # only decides THAT a lookup runs, never what is said
        # about it.
        if not _is_gated_chat(text) \
                and not _is_indirect_musing(text):
            try:
                from tools import research as _researchmod
                _weather = _researchmod.is_weather_ask(text)
                _rq = _researchmod.research_query(text)
            except Exception:
                _weather, _rq = False, None
            if (_weather or _is_bare_current_events(text)
                    or _is_explicit_lookup(text, _rq)):
                return {"action": "research",
                        "args": {"query": _rq or (text or "").strip()},
                        "guess": False, "shortlist": ["research"],
                        "decision_prompt": ""}
        shortlist = shortlist_turn(text, switches)
        if not shortlist:
            return _reply_decision([])
        # The direct-only rule (D14): an indirect musing is chat,
        # never a lookup — the decide brain (1B, v2) picks research
        # for it because "the weather" matches the current-events
        # rule, and v2 has no indirect-mention example. A direct
        # question still reaches the brain as before.
        if _is_indirect_musing(text):
            return _reply_decision(shortlist, "")
        _variant = _decision_prompt_variant(models_dir)
        prompt = _decision_prompt(
            text, shortlist, variant=_variant,
            self_slice=_self_model_slice(variant=_variant))
        if _brain is None:
            return _reply_decision(shortlist, prompt)
        if not _decision_brain_loadable(models_dir):
            return _reply_decision(shortlist, prompt)
        try:
            result = _brain.generate(
                "decide", prompt, models_dir=models_dir,
                max_tokens=DECISION_MAX_TOKENS, temperature=0,
                grammar=DECISION_GRAMMAR, force_single=True)
        except Exception:
            return _reply_decision(shortlist, prompt)
        if not isinstance(result, dict) or not result.get("ok"):
            return _reply_decision(shortlist, prompt)
        decision = _parse_decision(result.get("text") or "", shortlist)
        if decision is None:
            return _reply_decision(shortlist, prompt)
        decision["decision_prompt"] = prompt
        if decision["action"] == "ask":
            question = (decision["args"].get("question") or "").strip()
            if not question:
                return _reply_decision(shortlist, prompt)
            try:
                if _dialogue_state is not None:
                    _dialogue_state.set_pending(
                        "intent", question, text or "", heard=text or "")
            except Exception:
                pass
        return decision
    except Exception:
        return _reply_decision([])


# --- Harness: execute ------------------------------------------------


def _truncate(text, limit=OBSERVATION_MAX_CHARS):
    text = text or ""
    if len(text) > limit:
        return text[:limit] + "\n... (cut off here — that is all I read)"
    return text


def _run_research(args, base=None):
    """Search the web and read the best page, through the
    research module's shared lookup (Nov 22, B4 fix — the old
    research door's search + read + assemble, now a report the
    talk brain answers with instead of a reply on its own).
    ``base`` is the tree the turn runs in — the gate reads those
    switches, not the live file, so a test tree with the network
    off refuses here too. A search failure is an error (the talk
    brain explains it in its own words); no hits is a real
    observation ("I searched and found nothing"). Never raises."""
    from tools import research as researchmod
    query = (args.get("query") or "").strip()
    if not query:
        return {"ok": False, "observation": "",
                "error": "There was nothing to look up."}
    sw_path = None
    if base:
        try:
            sw_path = Path(base) / "self" / "switches.json"
        except Exception:
            sw_path = None
    got = researchmod.search_and_read(query, switches_path=sw_path)
    if not isinstance(got, dict) or not got.get("ok"):
        err = got.get("error") if isinstance(got, dict) \
            else "no reason given"
        return {"ok": False, "observation": "",
                "error": "I could not look that up (%s)." % err}
    return {"ok": True,
            "observation": _truncate(got.get("text") or ""),
            "error": None}


def _run_recall(args, store):
    from tools import forever_memory as fm
    query = (args.get("query") or "").strip()
    if not query:
        return {"ok": False, "observation": "",
                "error": "There was nothing to recall."}
    if store is None:
        try:
            store = fm.load_memories()
        except Exception:
            store = fm.empty_store()
    hits = fm.retrieve(store, query, top_k=5, graph_leg=True)
    if not hits:
        return {"ok": True,
                "observation": "Nothing in memory about %r." % query,
                "error": None}
    lines = [fm.memory_block_line(h["row"]) for h in hits]
    return {"ok": True,
            "observation": _truncate("\n".join(lines)), "error": None}


def _run_file_read(args, base):
    path_text = (args.get("path") or "").strip().strip("\"'")
    if not path_text:
        return {"ok": False, "observation": "",
                "error": "No file was named."}
    root = Path(base).resolve() if base else Path(__file__).resolve().parent.parent
    try:
        target = (root / path_text).resolve()
    except Exception:
        return {"ok": False, "observation": "",
                "error": "I could not read %r." % path_text}
    # Read-only, inside this tree only. Own code is never changed
    # (this only reads); secrets, the self/ records, and hidden
    # files are never read at all.
    try:
        target.relative_to(root)
    except ValueError:
        return {"ok": False, "observation": "",
                "error": "That file is outside what I can read."}
    lowered = path_text.replace("\\", "/").lower()
    if (lowered.startswith("self/") or "/self/" in lowered
            or "/.env" in lowered or lowered.endswith(".env")
            or "credentials" in lowered or lowered.endswith(".pem")
            or lowered.endswith(".key")):
        return {"ok": False, "observation": "",
                "error": "I do not read that kind of file."}
    if any(part.startswith(".") for part in target.relative_to(root).parts):
        return {"ok": False, "observation": "",
                "error": "I do not read hidden files."}
    if not target.is_file():
        return {"ok": False, "observation": "",
                "error": "There is no file at %r." % path_text}
    try:
        if target.stat().st_size > FILE_READ_MAX_BYTES:
            return {"ok": False, "observation": "",
                    "error": "That file is too big to read in chat."}
        text = target.read_text(encoding="utf-8")
    except Exception:
        return {"ok": False, "observation": "",
                "error": "I could not read %r — it may not be text."
                % path_text}
    return {"ok": True,
            "observation": _truncate("From %s:\n%s" % (path_text, text)),
            "error": None}


def _run_ground(args):
    from tools import grounding as groundmod
    built = groundmod.ground()
    if not isinstance(built, dict) or not built.get("ok"):
        err = built.get("error") if isinstance(built, dict) \
            else "no reason given"
        return {"ok": False, "observation": "",
                "error": err or "I could not look at the screen."}
    return {"ok": True,
            "observation": _truncate(groundmod.format_list(built)),
            "error": None}


def _run_think(args, ctx):
    """The "think" action (V40.7 Slice 3, item H): a task
    that needs working through step by step runs through the
    unified ReAct loop (tools/thinking.py) — Thought -> one
    tool call -> Observation -> think again, step cap 8.
    The loop's answer rides back as the observation, so the
    talk brain reports it in its own words; a loop that
    stopped to ask (a destructive action needing a yes, or
    something missing) comes back as a successful observation
    carrying the question — the question is what the owner
    needs to hear, not a failure to re-plan. A loop that hit
    the step cap comes back not-ok with its summary, and the
    harness's re-plan may try something else once. Never
    raises."""
    task = (args.get("task") or "").strip()
    if not task:
        return {"ok": False, "observation": "",
                "error": "There was nothing to think through."}
    try:
        from tools import thinking as _think
    except Exception as e:
        return {"ok": False, "observation": "",
                "error": "The thinking loop could not load (%s)."
                         % e.__class__.__name__}
    generate_fn = (ctx or {}).get("generate_fn")
    if generate_fn is None:
        try:
            from tools import brain as _brain

            def generate_fn(prompt, _b=_brain):
                return _b.generate("chat", prompt,
                                   max_tokens=400)
        except Exception:
            generate_fn = None
    if generate_fn is None:
        return {"ok": False, "observation": "",
                "error": "There was no brain to think with."}
    result = _think.run_react(
        task, generate_fn, ctx=ctx,
        store=(ctx or {}).get("store"),
        base=(ctx or {}).get("base"))
    if not isinstance(result, dict):
        return {"ok": False, "observation": "",
                "error": "The thinking loop gave back nothing usable."}
    if result.get("question"):
        return {"ok": True,
                "observation": _truncate(result["question"]),
                "error": None}
    if result.get("ok"):
        return {"ok": True,
                "observation": _truncate(result.get("answer") or ""),
                "error": None}
    return {"ok": False,
            "observation": _truncate(result.get("answer") or ""),
            "error": None}


def _run_workbench(args, switches, base):
    from tools import workbench as wbmod
    script = (args.get("script") or "").strip()
    if not script:
        return {"ok": False, "observation": "",
                "error": "No script was named."}
    ref, script_args = wbmod.parse_script_ref(script)
    if not ref:
        return {"ok": False, "observation": "",
                "error": "I could not find a script in %r." % script}
    result = wbmod.run_chat_script(ref, switches=switches, base=base,
                                   args=script_args)
    if isinstance(result, dict) and result.get("refused"):
        return {"ok": False, "observation": "",
                "error": result["refused"]}
    return {"ok": True,
            "observation": _truncate(
                wbmod.format_run_result(result, ref)), "error": None}


_RUNNERS = {
    "research": lambda args, ctx: _run_research(
        args, ctx.get("base")),
    "recall": lambda args, ctx: _run_recall(args, ctx.get("store")),
    "file": lambda args, ctx: _run_file_read(args, ctx.get("base")),
    "ground": lambda args, ctx: _run_ground(args),
    "workbench": lambda args, ctx: _run_workbench(
        args, ctx.get("switches"), ctx.get("base")),
    "think": lambda args, ctx: _run_think(args, ctx),
}


# --- Verify-and-reflect ------------------------------------------------
# The kind a direct action is checked and lessoned under:
# "do_channel:<action>" — the same key the lessons are shown back
# under, so a lesson written after a failure is read before the
# next run of the same action.


def _kind_for(action):
    return "do_channel:%s" % (action or "")


def _asked_text(action, args, asked=None):
    """What was asked, in plain words — the turn text when the
    caller passes it, else the action's own argument."""
    if asked and str(asked).strip():
        return " ".join(str(asked).split())
    for key in ("query", "task", "path", "script"):
        value = (args or {}).get(key)
        if value and str(value).strip():
            return " ".join(str(value).split())
    if action == "ground":
        return "what is on the screen"
    return action or ""


def _lessons_before(action, base):
    """The lessons to show back before this action runs — the
    one-line lessons verify-and-reflect wrote after past
    failures, plus any owner-taught rules. "" when there is
    nothing to show. Never raises; a missing guide shows
    nothing instead of breaking the run."""
    try:
        if _corrections is not None:
            text = _corrections.show_back_action(action, base=base)
            if text:
                return text
        if _self_guide is not None:
            return _self_guide.lessons_for(_kind_for(action),
                                          base=base) or ""
    except Exception:
        pass
    return ""


def _verify_after(action, asked, outcome, switches, base):
    """Check the finished action against what was asked, using
    real signals only. On failure a one-line lesson is written
    for next time; on success any demotion clears. Returns the
    verify dict, or None when the guide is absent. Never raises."""
    try:
        if _self_guide is None:
            return None
        return _self_guide.verify_and_reflect(
            _kind_for(action), asked, outcome, base=base,
            switches=switches)
    except Exception:
        return None


def _bigger_brain_pick(decision_prompt, switches, models_dir):
    """Ask the bigger brain to pick, per the task interface.
    Returns a parsed decision dict, or None on any failure."""
    try:
        fn = getattr(_parallel_brains, "decide_with_bigger_brain", None)
        if fn is None or not decision_prompt:
            return None
        result = fn(decision_prompt, switches, models_dir)
        if not isinstance(result, dict) or not result.get("ok"):
            return None
        return _parse_decision(
            result.get("text") or "", [],
            allowed={"reply", "ask"} | set(_ACTION_BY_NAME))
    except Exception:
        return None


# --- ReAct loop (Nov 21, deeper understanding, direction 2) --------
# plan → act → observe → reconsider, inside one turn. After an
# action runs, its outcome is OBSERVED — recorded in the
# situation model, so the next decision in the same turn sees
# what happened instead of guessing. On a failed or empty
# outcome Wren RE-PLANS instead of ploughing on: one short
# grammar-constrained decision with the failure in the prompt.
# The re-plan is asked of the reasoning brain first (the
# Reasoner slot — a distilled reasoning model when one is on
# disk), falling back to the decide slot when there is none;
# either way a missing brain, a failed call, or bad JSON is no
# re-plan, and the loop stops plainly. The failed action is
# never picked again in the same turn. A re-plan that would
# run a side-effect action stops and ASKS the owner instead —
# the first attempt already failed, so an irreversible step on
# a re-plan is the case where asking earns its keep. The ask
# sets NO pending record (audit §3 D4: a "yes" to a
# do-channel ask that re-runs the same turn loops forever) —
# the question names the proposed step, and the owner answers
# it as a fresh turn.


def _observe_step(action, outcome, asked, base):
    """Record one finished action in the situation model — the
    observe step. What was tried and what happened, in one
    plain line, so the next decision (and the next turn) can
    see it. Best-effort: a failed write never fails the turn.
    Never raises."""
    try:
        if _dialogue_state is None:
            return
        outcome = outcome or {}
        if outcome.get("ok") and (outcome.get("observation") or "") \
                .strip():
            detail = " ".join(
                str(outcome.get("observation")).split())[:200]
            line = "Tried %s: %s" % (action or "", detail)
        elif outcome.get("error"):
            line = "Tried %s and it failed: %s" % (
                action or "",
                " ".join(str(outcome.get("error")).split())[:200])
        else:
            line = "Tried %s and it came back empty." % (action or "")
        updates = {"just_happened": line}
        if (asked or "").strip():
            updates["what"] = " ".join(str(asked).split())[:500]
        _dialogue_state.update_situation(updates, base=base)
    except Exception:
        pass


def _replan_prompt(asked, failed_action, error, observation,
                   shortlist):
    """The re-plan decision prompt: the original ask, what was
    tried, and what happened — with the failed action barred.
    Same shape as the first decision prompt, so the same
    grammar and parser apply."""
    lines = [
        "You are deciding what to DO next. You already tried one "
        "thing and it did not work — decide again with what "
        "happened in mind, instead of trying the same thing.",
        "",
        "The owner originally asked:",
        (asked or "").strip(),
        "",
        "What you tried: %s" % (failed_action or ""),
        "What happened: %s" % (
            (error or "").strip() or
            "it came back empty, with nothing to show for it."),
        "",
        "Direct actions you may pick — only these, never any other:",
    ]
    for name in shortlist:
        action = _ACTION_BY_NAME.get(name)
        if not action or name == failed_action:
            continue
        args = (" Args: {%s}." % action["args"]) if action["args"] \
            else " Args: none."
        lines.append("- %s: %s%s" % (name, action["description"], args))
    lines.extend([
        "- reply: just talk — nothing more to try, or the turn "
        "needs no action.",
        "- ask: only when there is nothing to try — the turn is "
        "missing information you cannot get yourself (a name, a "
        "place, a choice only the owner can make). Args: "
        '{"question": "one short question"}.',
        "",
        "Rules:",
        "- Never pick %s again — it just failed."
        % (failed_action or "the failed action"),
        "- If this is just talk now, pick reply. Never force an "
        "action.",
        "- Never pick an action that is not listed above.",
        "- Never invent arguments — use the owner's own words for "
        "query, path, script, or task.",
        "",
        "Answer with JSON only.",
    ])
    return "\n".join(lines)


def _replan_brain_loadable(task, models_dir=None):
    """The same cheap loadability guard as the first decision
    (_decision_brain_loadable), for the re-plan's brain: never
    thrash loading a brain that cannot fit. The re-plan is
    skipped when its brain cannot load, and the loop stops
    plainly. Never raises; unmeasurable means proceed."""
    try:
        if _brain is None:
            return False
        routed = _brain.route(task, models_dir=models_dir)
        if not routed or not routed.get("model"):
            return False
        return _decision_brain_loadable(models_dir, task=task)
    except Exception:
        return True


def _replan_decision(asked, failed_action, error, observation,
                     allowed, switches, models_dir=None):
    """One re-plan decision after a failed step. ``allowed`` is
    the set of action names the turn may pick (the shortlist,
    or every action when execute was called without one).
    Returns the parsed decision dict, or None when there is
    nothing to re-plan with (no action left, no brain, a
    failed call, bad JSON). The reasoning brain ("reason"
    task — the Reasoner slot) is tried first; the decide slot
    is the fallback. Never raises."""
    try:
        candidates = [name for name in sorted(allowed or ())
                      if name in _ACTION_BY_NAME
                      and name != failed_action]
        if not candidates:
            return None
        prompt = _replan_prompt(asked, failed_action, error,
                                observation, candidates)
        if _brain is None:
            return None
        allowed_set = {"reply", "ask"} | set(candidates)
        for task in ("reason", "decide"):
            if not _replan_brain_loadable(task, models_dir):
                continue
            try:
                result = _brain.generate(
                    task, prompt, models_dir=models_dir,
                    max_tokens=DECISION_MAX_TOKENS, temperature=0,
                    grammar=DECISION_GRAMMAR, force_single=True)
            except Exception:
                result = None
            if not isinstance(result, dict) or not result.get("ok"):
                continue
            decision = _parse_decision(result.get("text") or "",
                                       candidates,
                                       allowed=allowed_set)
            if decision is not None:
                return decision
        return None
    except Exception:
        return None


def _run_one_step(action, args, switches, base, asked, store=None,
                  generate_fn=None):
    """One loop step: the lessons for this action shown back,
    the action run, the outcome checked against what was
    asked (verify-and-reflect), and the outcome observed into
    the situation model. Returns (outcome, observation,
    verification, lessons). Never raises."""
    try:
        lessons = _lessons_before(action, base)
    except Exception:
        lessons = ""
    ctx = {"switches": switches, "store": store, "base": base,
           "generate_fn": generate_fn}
    try:
        outcome = _RUNNERS[action](args, ctx)
    except Exception as e:
        outcome = {"ok": False, "observation": "",
                   "error": "I could not do that (%s)."
                   % e.__class__.__name__}
    if not isinstance(outcome, dict):
        outcome = {"ok": False, "observation": "",
                   "error": "I could not do that."}
    observation = outcome.get("observation") or ""
    try:
        verification = _verify_after(
            action, _asked_text(action, args, asked),
            {"ok": bool(outcome.get("ok")),
             "error": outcome.get("error") or "",
             "empty": bool(outcome.get("ok")) and not observation.strip(),
             "refusal": False, "needs_you": False},
            switches, base)
    except Exception:
        verification = None
    _observe_step(action, outcome, asked, base)
    # Action ledger (V40.10): what Wren just did, so the
    # already-did-it door can match a repeat of the same ask
    # later. One record per executed action — the observation
    # is what was done, the asked text is the context, so a
    # repeat of the same ask in the same words matches and a
    # different ask does not. A failed action records as
    # "failed": tried, not done — it never satisfies the door.
    try:
        from tools import action_ledger as _ledgermod
        _did = (" ".join(str(observation).split())[:200]
                if observation.strip() else
                " ".join(str(outcome.get("error") or "").split())[:200])
        _ledgermod.record(
            base=base, action=action or "", canonical=action or "",
            did=_did or None, for_whom="owner",
            context=_asked_text(action, args, asked),
            source="asked",
            outcome="ok" if outcome.get("ok") else "failed")
    except Exception:
        pass
    if lessons:
        body = observation or outcome.get("error") or ""
        observation = ("Lesson from last time:\n%s\n\n%s"
                       % (lessons, body)) if body else \
            ("Lesson from last time:\n%s" % lessons)
    return outcome, observation, verification, lessons


def execute(action, args, switches, decision=None, decision_prompt=None,
            models_dir=None, shortlist=None, store=None, base=None,
            asked=None, generate_fn=None):
    """The harness. Validates the action is in the shortlist AND
    its switch is on; refuses plainly (switch named, "turn it on")
    when not — the refusal is brain-reasoned (V37, no canned
    replies): the harness decides THAT it refuses, the brain
    decides what to SAY about it, with the plain sentence only
    as the fallback when the brain is genuinely unavailable.
    ``generate_fn`` is the test seam for that brain call. A
    low-confidence decision (a guess) escalates the
    pick to the bigger brain when a decision prompt is given; on
    a bigger-brain failure the TRY guess stands. Before the run
    the lessons for this action are shown back; after the run the
    guide checks the outcome against what was asked
    (verify-and-reflect) and writes a one-line lesson on failure.
    Runs the action through the underlying functions and returns
    {"ok", "action", "observation", "refusal", "error",
    "via_bigger_brain", "lessons", "verification", "steps",
    "question"}. ReAct loop (Nov 21): a failed or empty step is
    observed into the situation model and re-planned (reasoning
    brain first, decide slot fallback), at most MAX_REACT_STEPS
    tries; a re-plan that would run a side-effect action, or a
    re-plan that picks "ask", returns action "ask" with the
    question instead of running. "steps" is the per-step trace
    ([{"action", "ok", "observation", "error"}]); "question"
    is the stop-and-ask question, else None. Never raises.
    ``asked`` is the turn text when the caller has it — what the
    check measures the outcome against; without it the action's
    own argument is used."""
    args = dict(args or {})
    try:
        if _channel_killed(switches):
            refusal = _killed_refusal(
                "The Master switch is off, so I cannot do that "
                "right now. Turn it on if you want me to use it.",
                ("master", "off"), generate_fn)
            return {"ok": False, "action": action, "observation": "",
                    "refusal": refusal, "error": None,
                    "via_bigger_brain": False, "steps": [],
                    "question": None}
        if action == "plan":
            return {"ok": False, "action": action, "observation": "",
                    "refusal": None,
                    "error": "Plans run through draft_and_run, not here.",
                    "via_bigger_brain": False, "steps": [],
                    "question": None}
        if action == "day":
            return {"ok": False, "action": action, "observation": "",
                    "refusal": None,
                    "error": "Days run through run_day, not here.",
                    "via_bigger_brain": False, "steps": [],
                    "question": None}
        allowed = set(shortlist) if shortlist is not None \
            else set(_ACTION_BY_NAME)
        if action not in allowed or action not in _ACTION_BY_NAME:
            return {"ok": False, "action": action, "observation": "",
                    "refusal": None,
                    "error": ("That is not one of the actions I "
                              "shortlisted for this turn, so I did "
                              "not do it."),
                    "via_bigger_brain": False, "steps": [],
                    "question": None}
        entry = _ACTION_BY_NAME[action]
        via_bigger = False
        # Low confidence (a TRY guess) escalates the DECISION only.
        if (decision and decision.get("guess") and decision_prompt):
            bigger = _bigger_brain_pick(decision_prompt, switches,
                                        models_dir)
            if bigger is not None and bigger.get("action") == "reply":
                # The bigger brain decided no action is needed.
                return {"ok": True, "action": "reply",
                        "observation": "", "refusal": None,
                        "error": None, "via_bigger_brain": True,
                        "steps": [], "question": None}
            if bigger is not None and bigger.get("action") not in (
                    None, "ask"):
                pick = bigger["action"]
                if pick in allowed and pick in _ACTION_BY_NAME:
                    action = pick
                    args = bigger.get("args") or {}
                    entry = _ACTION_BY_NAME[action]
                    via_bigger = True
            # A bigger-brain failure, an ask pick, or an unlisted
            # pick all fall back to the TRY guess.
        if not _switch_on(switches, entry["switch"]):
            return {"ok": False, "action": action, "observation": "",
                    "refusal": _off_switch_refusal(
                        entry["switch"], generate_fn),
                    "error": None, "via_bigger_brain": via_bigger,
                    "lessons": "", "verification": None, "steps": [],
                    "question": None}
        # ReAct loop (Nov 21, deeper understanding, direction
        # 2): run, observe, re-plan on failure — at most
        # MAX_REACT_STEPS tries, then the failure is reported
        # plainly. The first action runs under the TRY rule
        # exactly as before (a guess runs and says so); only a
        # RE-PLAN that would run a side-effect action stops and
        # asks the owner instead. A refused or never-run action
        # never reaches the check, so a switch-off refusal is
        # never recorded as a failure.
        steps = []
        outcome, observation, verification, lessons = (
            None, "", None, "")
        current_action, current_args = action, args
        for _step_no in range(MAX_REACT_STEPS):
            outcome, observation, verification, lessons = \
                _run_one_step(current_action, current_args,
                              switches, base, asked, store=store,
                              generate_fn=generate_fn)
            steps.append({"action": current_action,
                          "ok": bool(outcome.get("ok")),
                          "observation":
                              outcome.get("observation") or "",
                          "error": outcome.get("error") or ""})
            if outcome.get("ok") and \
                    (outcome.get("observation") or "").strip():
                break
            if _step_no >= MAX_REACT_STEPS - 1:
                break
            replan = _replan_decision(
                asked, current_action, outcome.get("error") or "",
                outcome.get("observation") or "", allowed,
                switches, models_dir)
            if replan is None or replan.get("action") in (
                    None, "reply"):
                break
            if replan.get("action") == "ask":
                question = ((replan.get("args") or {}).get("question")
                            or "").strip()
                if not question:
                    break
                return {"ok": False, "action": "ask",
                        "observation": "", "refusal": None,
                        "error": None, "question": question,
                        "via_bigger_brain": via_bigger,
                        "lessons": lessons,
                        "verification": verification, "steps": steps}
            pick = replan["action"]
            if pick == current_action or pick not in allowed \
                    or pick not in _ACTION_BY_NAME:
                break
            pick_entry = _ACTION_BY_NAME[pick]
            if pick_entry.get("side_effect"):
                # Stop-and-ask: the first attempt already
                # failed, so an irreversible step on a re-plan
                # is the case where asking earns its keep. The
                # question names both steps, and sets NO pending
                # record — the owner answers it as a fresh turn.
                return {"ok": False, "action": "ask",
                        "observation": "", "refusal": None,
                        "error": None,
                        "question": ("I tried %s and it did not "
                                     "work. Should I try %s instead?"
                                     % (current_action, pick)),
                        "via_bigger_brain": via_bigger,
                        "lessons": lessons,
                        "verification": verification, "steps": steps}
            if not _switch_on(switches, pick_entry["switch"]):
                return {"ok": False, "action": pick,
                        "observation": "",
                        "refusal": _off_switch_refusal(
                            pick_entry["switch"], generate_fn),
                        "error": None, "via_bigger_brain": via_bigger,
                        "lessons": lessons,
                        "verification": verification, "steps": steps}
            current_action = pick
            current_args = replan.get("args") or {}
        return {"ok": bool(outcome.get("ok")), "action": current_action,
                "observation": observation,
                "refusal": None, "error": outcome.get("error"),
                "via_bigger_brain": via_bigger,
                "lessons": lessons, "verification": verification,
                "steps": steps, "question": None}
    except Exception as e:
        return {"ok": False, "action": action, "observation": "",
                "refusal": None,
                "error": "I could not do that (%s)."
                % e.__class__.__name__,
                "via_bigger_brain": False, "steps": [],
                "question": None}


# --- Plans -----------------------------------------------------------


def run_plan(task_text, switches, models_dir=None, base=None):
    """"plan": draft the plan on its own first, then do it — no
    owner approval (Bunny, Nov 17). Primary path is
    steps_engine.draft_and_run(task_text, switches, models_dir)
    -> (job, reply_text, error). If that entry point is not there
    yet (parallel build), compose draft_plan -> approve_plan ->
    run_job from the same module. Returns the reply string.
    Never raises."""
    task_text = (task_text or "").strip()
    if not task_text:
        return "Write the task first — there is nothing to plan."
    try:
        if _steps_engine is not None:
            draft_and_run = getattr(_steps_engine, "draft_and_run", None)
            if draft_and_run is not None:
                job, reply_text, error = draft_and_run(
                    task_text, switches, models_dir)
                if reply_text:
                    return reply_text
                if error:
                    return error
                return "The plan ran, but there was no reply to show."
        if _steps_engine is None:
            return ("I could not plan that yet — the plan runner "
                    "is not loaded.")
        job, error = _steps_engine.draft_plan(
            task_text, switches=switches, models_dir=models_dir)
        if error or job is None:
            return error or "I could not draft a plan for that task."
        job, error = _steps_engine.approve_plan(job)
        if error:
            return error
        report = _steps_engine.run_job(job, switches=switches)
        lines = (report or {}).get("lines") or []
        if lines:
            return "\n".join(lines)
        return _steps_engine.status_line(job)
    except Exception as e:
        return ("I could not plan that (%s)." % e.__class__.__name__)


# --- The day door ----------------------------------------------------
# "Take control of my PC and handle all my work for the day" / "open
# the tasks file and handle everything on it" (Bunny, Nov 17): the
# tasks file on the Desktop is opened, its items are worked through
# one at a time, and the day report is the reply. The full day-runner
# loop (resume after restart, a needs-you queue across the day) is
# the build after V36 — this is one pass, in one turn, with the
# day-state file on disk so a later run picks up where it left off.


def _day_desktop_dir(base, desktop_dir=None):
    """The Desktop to look for the tasks file in. An explicit dir
    wins; then a "desktop" folder under the tree (the harness and
    test trees keep one there); else None, which means the real
    Desktop search (~/Desktop, OneDrive, %USERPROFILE%). Never
    raises."""
    try:
        if desktop_dir:
            p = Path(desktop_dir)
            if p.is_dir():
                return p
        if base:
            cand = Path(base) / "desktop"
            if cand.is_dir():
                return cand
        return None
    except Exception:
        return None


def _day_item_outcome_done(item_text, job, projects_dir):
    """True when a day item's deliverable exists even though its
    job failed (V36, day fix9, Nov 18). For a "Write a <thing>
    with <content>" item the deliverable is the file the task
    itself names — shopping-list.txt with the items in it,
    under the job's project dir, read back to prove the content
    is really there. Anything else (no derivable file, no job,
    file missing, content not in it) is False — the item stays
    failed. Never raises."""
    try:
        if job is None or _steps_engine is None:
            return False
        name, content = _steps_engine._derive_write_from_task(
            item_text or "")
        if not name or not content:
            return False
        from tools import tasks as _tasksmod
        pdir = _tasksmod.project_dir_of(
            job.get("project") or "plan", projects_dir)
        target = Path(pdir) / name
        if not target.is_file():
            return False
        return content in target.read_text(encoding="utf-8")
    except Exception:
        return False


def run_day(text, switches, models_dir=None, base=None,
            desktop_dir=None, bindings=None, day=None,
            jobs_dir=None, runs_dir=None, projects_dir=None,
            today=None, generate_fn=None):
    """Open the tasks file on the Desktop and handle everything on
    it — one pass, in one turn. Returns the reply string: the day
    report in plain words, or the plain reason it could not run.
    Never raises.

    Safe items run unattended (file work, research, writing,
    organizing) — one plan job each, one re-plan per item
    (max_replans=1, the day setting). Gated items (login, send,
    payment, delete, a human choice) are skipped and carried on
    past — they wait for her, listed in the report and in a
    letter in the LETTERS folder for when she gets back around
    (Bunny, Nov 17). The day-state file is saved after every
    item, so a crash loses at most the item in progress. A
    finished run is verified (do_channel:day) — a failure there
    writes one lesson for next time. The automation switch is
    the gate: off names the switch and tells her to turn it on.
    The gate refusals are brain-reasoned (V37, no canned
    replies), with the plain sentence only as the fallback when
    the brain is genuinely unavailable; ``generate_fn`` is the
    test seam for that brain call.
    """
    from tools import day_tasks as _dt
    text = (text or "").strip()
    if not text:
        return ("Write what you want me to handle first — there "
                "is nothing to do.")
    if _channel_killed(switches):
        return _killed_refusal(
            "The Master switch is off, so I cannot do that right "
            "now. Turn it on if you want me to use it.",
            ("master", "off"), generate_fn)
    if not _switch_on(switches, "automation"):
        return _off_switch_refusal("automation", generate_fn)
    desk = _day_desktop_dir(base, desktop_dir)
    if bindings is None:
        try:
            from tools import paraphrase as _para
            found = _para.canonical_day_intent(
                text, observed_names=_dt.observed_desktop_names(desk))
            bindings = found[1] if found else {}
        except Exception:
            bindings = {}
    path, _score, reason = _dt.find_task_file_detail(desk, "tasks")
    if path is None:
        return reason
    parsed, err = _dt.read_task_file(path)
    if err:
        return ("I found the tasks file, but %s" % err)
    run_date = day or today or None
    state = _dt.new_day_state(
        text, "handle my work for the day", parsed["items"],
        bindings=bindings, source_file=path, today=run_date)
    _dt.save_day_state(state, base=base)
    # Lessons shown back before this run — on the state, where
    # the next run reads them, not in the owner's report.
    lessons = _lessons_before("day", base)
    if lessons:
        state["lessons_shown"] = lessons
        _dt.save_day_state(state, base=base)
    for index, item in enumerate(list(state.get("items") or [])):
        status = (item or {}).get("status") or "todo"
        if status in ("done", "failed", "needs_you", "skipped"):
            continue
        _dt.set_current(state, index)
        _dt.save_day_state(state, base=base)
        job = None
        reply_text = ""
        error = None
        try:
            if _steps_engine is not None:
                draft_and_run = getattr(_steps_engine,
                                        "draft_and_run", None)
                if draft_and_run is not None:
                    job, reply_text, error = draft_and_run(
                        item.get("text") or "", switches,
                        models_dir=models_dir, jobs_dir=jobs_dir,
                        runs_dir=runs_dir, projects_dir=projects_dir,
                        today=state.get("date"), max_replans=1,
                        min_steps=1)
        except Exception as e:
            job, error = None, ("I could not run that item (%s)."
                                % e.__class__.__name__)
        if job is not None and job.get("status") == "done":
            proof = (job.get("report_path")
                     or "the plan ran clean (job %s)"
                     % (job.get("id") or "?"))
            _dt.mark_item_done(state, index, proof,
                               note=(reply_text or "")[:200] or None)
            _dt.record_verified_success(state, index)
        elif job is not None and job.get("status") == "needs_you":
            _dt.update_item(
                state, index, "needs_you",
                reason=(job.get("stop_reason")
                        or "that item needs you — I stopped to ask"))
        elif _day_item_outcome_done(
                item.get("text") or "", job, projects_dir):
            # Outcome check (V36, day fix9, Nov 18): the plan's
            # bookkeeping may fail on padding steps after the
            # real work is done — the 3B drafts a 10-step plan
            # for a 1-step item, and a later invented step fails
            # the job even though the file it was asked for is
            # written and read back. The item is done when its
            # deliverable exists, not when every drafted step
            # says so: the file is the proof.
            _name, _content = _steps_engine._derive_write_from_task(
                item.get("text") or "")
            _dt.mark_item_done(
                state, index, "%s (written and read back)" % _name,
                note=(reply_text or "")[:200] or None)
            _dt.record_verified_success(state, index)
        else:
            blocker = (error or (job or {}).get("stop_reason")
                       or "it could not be verified")
            _dt.update_item(state, index, "failed", reason=blocker)
        _dt.clear_current(state)
        _dt.save_day_state(state, base=base)
    report = _dt.format_day_report(state)
    try:
        letter = _dt.write_day_letter(state, base=base,
                                      today=state.get("date"))
        if isinstance(letter, dict) and letter.get("path"):
            state["letter_path"] = letter["path"]
    except Exception:
        pass
    _dt.save_day_state(state, base=base)
    # Verify-and-reflect on the run itself (do_channel:day): the
    # file was found and the items were worked, so the run did
    # what was asked — a failure here would be the run itself
    # breaking, not an item failing. Items that failed or wait
    # are in the report and the letter, not a lesson.
    try:
        state["verify"] = _verify_after(
            "day", text,
            {"ok": True, "error": "", "empty": False,
             "refusal": False,
             "needs_you": any(
                 (i or {}).get("status") == "needs_you"
                 for i in state.get("items") or [])},
            switches, base)
    except Exception:
        pass
    _dt.save_day_state(state, base=base)
    return report


def handle_day_turn(text, switches, base=None, desktop_dir=None,
                    models_dir=None, day=None, jobs_dir=None,
                    runs_dir=None, projects_dir=None, today=None,
                    generate_fn=None):
    """The deterministic day door for the talk paths: a day ask,
    however she phrases it, is answered here — before the
    make-a-way fallback, so the offer never swallows it. Returns
    the day report, or None when the turn is not a day ask.
    ``generate_fn`` is the test seam for the brain-reasoned gate
    refusals inside run_day. Never raises."""
    try:
        from tools import paraphrase as _para
        from tools import day_tasks as _dt
        desk = _day_desktop_dir(base, desktop_dir)
        found = _para.canonical_day_intent(
            text, observed_names=_dt.observed_desktop_names(desk))
        if not found:
            return None
        _canonical, bindings = found
        return run_day(text, switches, models_dir=models_dir,
                       base=base, desktop_dir=desk,
                       bindings=bindings, day=day,
                       jobs_dir=jobs_dir, runs_dir=runs_dir,
                       projects_dir=projects_dir, today=today,
                       generate_fn=generate_fn)
    except Exception:
        return None
