"""Switch bundling for Wren PC (V28, Bunny's standing rule for all
our AI, Nov 15 2026): switches that depend on each other bundle
together. When the owner flips one switch ON, the switches it needs
to work also turn ON with it, and the app tells her plainly that
it did. When she flips a needed switch OFF, the switches that need
it turn OFF too, and it tells her plainly. Otherwise people think
the thing is broken, because they wouldn't know they needed two
switches at once.

The map below is read from the ACTUAL switch definitions and the
code gates in this tree — every entry names the proof:
- app_control / browser_control need automation: permissions.py
  resolve() denies everything when automation is OFF, and the
  switch explanations say steps run only with the steps engine.
- remote_access needs automation the same way (its listener
  needs master AND automation, per its explanation) — but Master
  is NEVER cascaded on, so turning remote access on brings
  automation with it and says plainly that Master still has to
  be on before anything listens.
- voice_session / duplex_listening / handsfree need voice: the
  switch explanations say so in so many words, and
  tools/voice.py duplex_status() refuses duplex when voice is
  OFF ("Voice is OFF — duplex listening needs voice on").
- look_and_talk needs the camera (the camera switch: off means
  no camera capture of any kind) and a vision engine to see
  with (vision_builtin, the default-on built-in, or vision_vlm).
  The vision bundle fires only when NO vision engine is on at
  all: an engine already on is never swapped out.
- vision_mode (Real-time, Nov 28, V40.2) needs look-and-talk
  (the camera consent gate, which bundles the camera and an
  engine itself), the camera, the screen, a vision engine and
  the people tracker: the flip itself is the owner's yes for
  continuous watching, so it turns on what the mode needs.
  There is no OFF mirror: flipping back to Pictures turns
  nothing off.
- parallel_listen / parallel_watch / parallel_respond /
  parallel_act each need two_model ON (their explanations say
  so); parallel_all turns on all four at once (its explanation).
- avatar_motion only shows on the avatar beside chat (the
  avatar switch: off means the chat takes the whole window).
- watch_and_listen needs the voice session to hear (the
  listening mode is gated by voice_session, which gates all
  listening).
- morning_briefing's overnight learn pass searches the web
  (tools/dayreview.py), and tools/research.py's gate is the
  network switch — so the briefing brings the network on with
  it. The OFF direction is NOT mirrored on purpose: the
  briefing still briefs from what it already learned when the
  network is off, so turning the network off leaves the
  briefing switch exactly as the owner left it.

What is NOT in the map, and why (read from the same code):
- Alive mode has its OWN bundle (tools/alive.py: ON voice,
  hands-free, think-and-speak and soak; OFF removes them) — it
  is the one named bundle, approved as it stands, and it lives
  there, not here. A member flipped off DOES turn alive_mode
  off (the bundle no longer holds), which is an OFF entry here.
- Eyes-free is NOT a flip bundle: tools/switches.py
  eyes_free_active() ORs it in at read time (screen, look-and-
  talk and voice are effective while eyes_free is on), so its
  members are never flipped by it and never unflipped by it.
- Master is never turned on or off by a cascade at all.
  Unattended is never turned on OR off by a cascade — always
  the owner's own tap, every time.
- The people tracker is bundled ONLY by the Vision-mode flip
  to Real-time (Nov 28, V40.2 — Q1: the tracker watches when
  the mode is live). It is never bundled by the camera switch
  or look-and-talk — the camera gate still refuses plainly
  when off — and flipping back to Pictures turns it off for
  no one: the owner flips it off themselves.
- Teach-me is never bundled. Soak-and-digest has no single
  dependency: it works with any subset of senses.
- System audio, screen watch, workbench, files, web, tools,
  security, sync, radicale, knowledge graph, ask-my-files,
  music_gen, image_gen, the vision engines themselves, the
  camera itself, long-run, skill learning, reminders, auto
  backup, project-note extraction and ml_training need nothing
  that is a switch — ml_training has a hardware gate instead,
  which refuses plainly and is not a bundle.
- Bundling only ever cascades the OWNER's own tap (a switch
  flip on the Switches tab, in chat, or on the CLI). Session
  code that writes a switch as a side effect of starting or
  stopping a session (hands-free start/stop, the launch reset)
  calls the plain setter directly, never set_switch — so
  stopping a listening session never turns a mode off.

Stdlib only. Never raises: a resolver failure returns no
cascades, and the flip itself still lands.
"""

from collections import namedtuple

# One switch that came on/off with the owner's flip, and why.
Cascaded = namedtuple("Cascaded", ("key", "label", "why"))

# Short plain labels for the switches the bundles name.
SHORT_LABELS = {
    "automation": "Automation (steps engine)",
    "app_control": "App control",
    "browser_control": "Browser control",
    "remote_access": "Remote access",
    "voice": "Voice",
    "voice_session": "Voice separation",
    "duplex_listening": "Duplex listening",
    "handsfree": "Hands-free listening",
    "camera": "Camera",
    "people_tracker": "People tracker",
    "screen": "Screen watch",
    "vision_builtin": "Built-in vision",
    "vision_mode": "Vision mode",
    "vision_vlm": "Vision model",
    "look_and_talk": "Look-and-talk",
    "two_model": "Two-model",
    "parallel_listen": "Parallel — listen",
    "parallel_watch": "Parallel — watch",
    "parallel_respond": "Parallel — respond",
    "parallel_act": "Parallel — act",
    "parallel_all": "Parallel mode",
    "avatar": "Avatar beside the chat",
    "avatar_motion": "Avatar motion",
    "alive_mode": "Alive mode",
    "watch_and_listen": "Watch and listen to the screen with me",
    "morning_briefing": "Morning briefing",
    "network": "Network tools",
}


def label_for(key):
    """The short plain label for a switch key."""
    try:
        return SHORT_LABELS.get(key, key)
    except Exception:
        return key


# Switches no bundle ever turns ON, however the map is read.
NEVER_CASCADE_ON = frozenset({"master", "unattended"})

# Switches no bundle ever turns OFF.
NEVER_CASCADE_OFF = frozenset({"master", "unattended"})

# (flipped key, switch that comes on with it, why).
_ON = (
    ("app_control", "automation",
     "App control runs as steps in a plan Wren drafts on its own, and steps "
     "need the steps engine on"),
    ("browser_control", "automation",
     "Browser control runs as steps in a plan Wren drafts on its own, and "
     "steps need the steps engine on"),
    ("remote_access", "automation",
     "Remote access runs jobs Wren already planned, and jobs need the steps "
     "engine on"),
    ("voice_session", "voice",
     "Voice separation only runs while voice is on"),
    ("duplex_listening", "voice",
     "Duplex listening needs voice on to speak and hear at once"),
    ("handsfree", "voice",
     "Hands-free listening needs voice on to answer out loud"),
    ("look_and_talk", "camera",
     "A look needs the camera to see through"),
    ("look_and_talk", "vision_builtin",
     "A look needs a vision engine to see with"),
    ("vision_mode", "look_and_talk",
     "Real-time watching uses look-and-talk for the camera"),
    ("vision_mode", "camera",
     "Real-time camera needs the camera to see through"),
    ("vision_mode", "screen",
     "Real-time screen needs Screen watch to see the screen"),
    ("vision_mode", "vision_builtin",
     "Real-time vision needs a vision engine to see with"),
    ("vision_mode", "people_tracker",
     "Real-time vision watches who is in the room"),
    ("parallel_listen", "two_model",
     "Parallel listening needs the second model on"),
    ("parallel_watch", "two_model",
     "Parallel watching needs the second model on"),
    ("parallel_respond", "two_model",
     "Parallel responding needs the second model on"),
    ("parallel_act", "two_model",
     "Parallel acting needs the second model on"),
    ("parallel_all", "parallel_listen",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("parallel_all", "parallel_watch",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("parallel_all", "parallel_respond",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("parallel_all", "parallel_act",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("avatar_motion", "avatar",
     "Avatar motion only shows on the avatar beside chat"),
    ("watch_and_listen", "voice_session",
     "Watch-and-listen needs the voice session to hear"),
    ("morning_briefing", "network",
     "The overnight learn pass searches the web, and web "
     "searches need the network on"),
)

# (flipped key, switch that goes off with it, why).
_OFF = (
    ("automation", "app_control",
     "App control runs as steps in a plan Wren drafts on its own, and steps "
     "need the steps engine on"),
    ("automation", "browser_control",
     "Browser control runs as steps in a plan Wren drafts on its own, and "
     "steps need the steps engine on"),
    ("automation", "remote_access",
     "Remote access runs jobs Wren already planned, and jobs need the steps "
     "engine on"),
    ("voice", "voice_session",
     "Voice separation only runs while voice is on"),
    ("voice", "duplex_listening",
     "Duplex listening needs voice on to speak and hear at once"),
    ("voice", "handsfree",
     "Hands-free listening needs voice on to answer out loud"),
    ("voice_session", "watch_and_listen",
     "Watch-and-listen needs the voice session to hear"),
    ("camera", "look_and_talk",
     "A look needs the camera to see through"),
    ("two_model", "parallel_listen",
     "Parallel listening needs the second model on"),
    ("two_model", "parallel_watch",
     "Parallel watching needs the second model on"),
    ("two_model", "parallel_respond",
     "Parallel responding needs the second model on"),
    ("two_model", "parallel_act",
     "Parallel acting needs the second model on"),
    ("parallel_listen", "parallel_all",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("parallel_watch", "parallel_all",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("parallel_respond", "parallel_all",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("parallel_act", "parallel_all",
     "Parallel mode turns on all four parallel capabilities at once"),
    ("voice", "alive_mode",
     "Alive mode turns on voice, hands-free, think-and-speak "
     "and soak together"),
    ("handsfree", "alive_mode",
     "Alive mode turns on voice, hands-free, think-and-speak "
     "and soak together"),
    ("proactive_think_speak", "alive_mode",
     "Alive mode turns on voice, hands-free, think-and-speak "
     "and soak together"),
    ("soak_digest", "alive_mode",
     "Alive mode turns on voice, hands-free, think-and-speak "
     "and soak together"),
    ("avatar", "avatar_motion",
     "Avatar motion only shows on the avatar beside chat"),
)


def _engine_on(is_on):
    """A vision engine is on: built-in, or the vision-model slot."""
    try:
        return bool(is_on("vision_builtin")) or bool(is_on("vision_vlm"))
    except Exception:
        return False


def resolve_on(key, is_on):
    """Switches to turn ON with ``key``, in dependency order,
    transitive (watch-and-listen -> voice session -> voice).
    Only switches that are currently off; a switch already on is
    never listed, but the chain still runs through it. A vision
    bundle fires only when no vision engine is on at all. Never
    returns a NEVER_CASCADE_ON key, never the flipped key itself.
    Never raises."""
    try:
        out = []
        seen = set()
        queue = [key]
        while queue:
            current = queue.pop(0)
            for (frm, to, why) in _ON:
                if frm != current:
                    continue
                if to in seen or to in NEVER_CASCADE_ON:
                    continue
                if to == "vision_builtin" and _engine_on(is_on):
                    continue
                seen.add(to)
                queue.append(to)
                try:
                    already = bool(is_on(to))
                except Exception:
                    already = False
                if not already:
                    out.append(Cascaded(to, label_for(to), why))
        return out
    except Exception:
        return []


def resolve_off(key, was_on, is_on):
    """Switches to turn OFF with ``key``, in dependency order,
    transitive (voice -> voice session -> watch-and-listen). Only
    switches that are currently on. ``was_on`` is the flipped
    switch's value BEFORE this flip: when a vision switch goes
    off and no vision engine is left, look-and-talk goes off too
    — it needs an engine to see through — but only when the flip
    really turned an engine off (a flip of an already-off switch
    cascades nothing). Never returns a NEVER_CASCADE_OFF key,
    never the flipped key itself. Never raises."""
    try:
        out = []
        scheduled = {key}

        def on_now(k):
            if k in scheduled:
                return False
            try:
                return bool(is_on(k))
            except Exception:
                return False

        queue = [key]
        while queue:
            current = queue.pop(0)
            for (frm, to, why) in _OFF:
                if frm != current:
                    continue
                if to in scheduled or to in NEVER_CASCADE_OFF:
                    continue
                if not on_now(to):
                    continue
                scheduled.add(to)
                out.append(Cascaded(to, label_for(to), why))
                queue.append(to)
            # The vision-engine rule: this flip really turned an
            # engine off (the switch was on), and no engine is
            # left — the thing that needs one goes off too.
            if was_on and current in ("vision_builtin", "vision_vlm"):
                if not on_now("vision_builtin") \
                        and not on_now("vision_vlm"):
                    why = "A look needs a vision engine to see with"
                    if "look_and_talk" not in scheduled \
                            and "look_and_talk" not in NEVER_CASCADE_OFF \
                            and on_now("look_and_talk"):
                        scheduled.add("look_and_talk")
                        out.append(Cascaded("look_and_talk",
                                            label_for("look_and_talk"),
                                            why))
                        queue.append("look_and_talk")
        return out
    except Exception:
        return []


def cascade_parts(cascaded, on):
    """The "came on / went off with it" parts only, without the
    lead sentence — for a reply that already names the flipped
    switch ("already on"). "" when nothing cascaded."""
    if not cascaded:
        return ""
    if on:
        return " ".join("%s came on with it, because %s."
                        % (c.label, c.why) for c in cascaded)
    return " ".join("%s went off with it, because %s."
                    % (c.label, c.why) for c in cascaded)


def announce_on(flipped_label, cascaded):
    """Plain-words announcement for an ON cascade, or "" when
    nothing cascaded. Names every switch that came on, and why."""
    if not cascaded:
        return ""
    return "%s is on. %s" % (flipped_label, cascade_parts(cascaded, True))


def announce_off(flipped_label, cascaded):
    """Plain-words announcement for an OFF cascade, or "" when
    nothing cascaded. Names every switch that went off, and why."""
    if not cascaded:
        return ""
    return "%s is off. %s" % (flipped_label, cascade_parts(cascaded, False))
