"""Alive mode for Wren PC (V15, #4, first half).

One switch turning on voice + hands-free + think-and-speak +
soak together — the Alive bundle. The bundle is explicit: it
turns on exactly these switches and nothing else. It does NOT
touch mic/camera/screen/control/workbench/web: those stay
exactly as the owner left them, and vision only runs if its
own switches are on.

Alive only runs while the app is open on a PC that is on. It
is not a service and it does not run while the PC is asleep or
off. Closing the app stops Alive; reopening it does not
silently restart it — the owner turns it on again, explicitly.

Stdlib only. Never raises.
"""

# Switches Alive turns on as a bundle. This list is the whole
# bundle — nothing else is silently enabled.
BUNDLE_SWITCHES = ("voice", "handsfree", "proactive_think_speak",
                   "soak_digest")


def bundle_switches(switches):
    """Turn on the Alive bundle in a switches dict (a copy is
    returned; the caller's dict is untouched). Returns the new
    dict. Does NOT touch mic/camera/screen/control/workbench/
    web — those stay exactly as they were."""
    out = dict(switches or {})
    for key in BUNDLE_SWITCHES:
        out[key] = True
    return out


def unbundle_switches(switches):
    """Turn the Alive bundle back off. The long-run half has
    its own switch and is left alone — turning Alive off stops
    the aliveness, not the owner's long-run choice."""
    out = dict(switches or {})
    for key in ("voice", "handsfree", "proactive_think_speak",
                "soak_digest"):
        out[key] = False
    return out


def bundle_status(switches):
    """Which bundle switches are on, in plain words."""
    switches = switches or {}
    on = [k for k in BUNDLE_SWITCHES if switches.get(k)]
    off = [k for k in BUNDLE_SWITCHES if not switches.get(k)]
    if not off:
        return "Alive is fully on: %s." % ", ".join(on)
    if not on:
        return "Alive is off — none of %s is on." % ", ".join(off)
    return "Alive is partly on: on: %s; off: %s." % (
        ", ".join(on), ", ".join(off))
