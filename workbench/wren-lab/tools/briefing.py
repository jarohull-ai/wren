"""Morning briefing for Wren PC (V15, #5).

The owner sets a follow list of topics ("follow the coop
build", "follow the weather in Mandeville"). Overnight, while
idle, Wren learns about them — the existing research-learn
path plus memory rows. It briefs ONLY when asked ("brief me"
chat command, the GUI "Brief me" button, or `brief` on the
CLI) — never automatic, never pushed.

A briefing is built from what Wren actually has: memory rows
about each topic, plus any research-learn notes filed for it.
A topic with nothing new says so plainly instead of inventing
a briefing. The follow list lives in self/briefing.json;
learning notes are ordinary memory rows, so they travel with
backups like everything else.

Stdlib only. Never raises.
"""

import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
BRIEFING_FILE = BASE / "self" / "briefing.json"

FOLLOW_RE = re.compile(
    r"\b(follow|track|keep up with|watch)\s+(.+?)\s*$", re.I)
UNFOLLOW_RE = re.compile(
    r"\b(?:unfollow|stop (?:following|tracking)|forget about)\s+(.+?)\s*$",
    re.I)
BRIEF_RE = re.compile(
    r"\b(?:brief me|morning briefing|my briefing|what'?s the briefing)"
    r"\s*\??\s*$", re.I)


def _blank():
    return {"follows": []}


def _load(path=None):
    path = Path(path) if path else BRIEFING_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    follows = data.get("follows")
    if not isinstance(follows, list):
        follows = []
    return {"follows": [str(f) for f in follows]}


def _save(data, path=None):
    path = Path(path) if path else BRIEFING_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def list_follows(path=None):
    """The topics Wren is following, in the order added."""
    return list(_load(path)["follows"])


def add_follow(topic, path=None):
    """Follow a topic. Returns (added, message)."""
    topic = (topic or "").strip()
    if not topic:
        return False, "follow what? Name a topic, like \"follow the coop build\"."
    data = _load(path)
    if topic.lower() in [f.lower() for f in data["follows"]]:
        return False, "I am already following %s." % topic
    data["follows"].append(topic)
    _save(data, path)
    return True, "Following %s — I will learn about it overnight and brief you when you ask." % topic


def remove_follow(topic, path=None):
    """Stop following a topic. Returns (removed, message)."""
    topic = (topic or "").strip()
    data = _load(path)
    before = len(data["follows"])
    data["follows"] = [f for f in data["follows"]
                       if f.lower() != topic.lower()]
    if len(data["follows"]) == before:
        return False, "I was not following %s." % topic
    _save(data, path)
    return True, "Stopped following %s." % topic


def parse_briefing_command(text):
    """What a turn asks for: ("follow", topic), ("unfollow", topic),
    ("brief", None), or (None, None) when it is not a briefing turn.
    Forgiving (Nov 14): politeness around the request lands, and
    a negation before the verb refuses it ("don't follow the news"
    is not a follow)."""
    from tools import phrase_match as _pm
    text = _pm.strip_politeness_keep_case(text or "")
    # Match, not search, on the stripped text: the follow verb
    # must LEAD the request. "watch" is also a capability verb,
    # so a search would swallow "can you watch my screen?" as
    # a follow request for "my screen" (Nov 14 — the screen
    # switch-off answer never got a chance to run). The strip
    # above already moves "please follow ..." and "can you
    # follow ..." to the front, so nothing forgiving is lost.
    m = FOLLOW_RE.match(text)
    if m and not _pm.negated_before(text, m.start()):
        verb = (m.group(1) or "").lower()
        topic = m.group(2).strip()
        # "watch" is also a capability verb: "watch my screen"
        # is a Screen watch question, never a follow topic —
        # the capabilities door answers it, so this door must
        # not swallow it first (Nov 14).
        low = topic.lower().strip(" .?")
        if verb == "watch" and (
                low in ("my screen", "the screen") or
                low.startswith("my screen ") or
                low.startswith("the screen ")):
            return None, None
        return "follow", topic
    m = UNFOLLOW_RE.match(text)
    if m and not _pm.negated_before(text, m.start()):
        return "unfollow", m.group(1).strip()
    m = BRIEF_RE.match(text)
    if m and not _pm.negated_before(text, m.start()):
        return "brief", None
    return None, None


def _topic_words(topic):
    return [w for w in re.findall(r"[a-z0-9]+", (topic or "").lower())
            if len(w) > 2]


def _memory_matches(store, topic):
    """Live memory rows sharing a real topic word with the topic."""
    words = set(_topic_words(topic))
    if not words or not isinstance(store, dict):
        return []
    out = []
    for row in store.get("rows", []):
        if row.get("status") not in ("live", None) and \
                row.get("status") != "live":
            continue
        text = ((row.get("text") or "") + " " +
                (row.get("topic") or "")).lower()
        row_words = set(re.findall(r"[a-z0-9]+", text))
        if words & row_words:
            out.append(row)
    return out


def learn_briefing_topics(store, search_fn=None, today=None):
    """The overnight pass: for each followed topic, look it up
    (search_fn, when given — the research-learn path) and file
    what comes back as memory rows through the caller's store.
    Returns {topic: note} — a note per topic, honest about what
    was found and what was not. Pure: it never calls the network
    itself; without a search_fn it reports that plainly."""
    notes = {}
    for topic in list_follows():
        if search_fn is None:
            notes[topic] = ("no lookup was possible — research is "
                            "off, so nothing new was learned about %s."
                            % topic)
            continue
        try:
            found = search_fn(topic)
        except Exception as e:
            notes[topic] = "the lookup for %s failed (%s) — nothing learned." % (topic, e)
            continue
        if not found:
            notes[topic] = "nothing new found about %s." % topic
        else:
            notes[topic] = str(found)
    return notes


def prep_pack_lines(packs):
    """Prep packs for the briefing: one section, only when a
    pack is due. A pack is delivered before its thing, never
    during it — the caller decides timing (see
    tools/prep_pack.should_deliver); this only renders. Empty
    when there is nothing to get ready for."""
    packs = [p for p in (packs or []) if p]
    if not packs:
        return []
    lines = ["Getting ready:"]
    for pack in packs:
        if isinstance(pack, dict):
            from tools import prep_pack as _pp
            lines.append(_pp.format_pack(pack))
        else:
            lines.append(str(pack))
    return lines


def generate_briefing(store, path=None, today=None, desk_root=None,
                      prep_packs=None):
    """The briefing text, built only from what Wren has. One
    section per followed topic: the newest matching memory rows,
    or a plain \"nothing new\" line. Never invents. Returns the
    text ("" when nothing is followed).

    The business desk surfaces here too, but only when there
    is something to report: overdue invoices and open loops.
    A quiet desk adds nothing, so the briefing shape for a
    quiet desk is unchanged. Prep packs (Stage 3 S3-2) surface
    the same way: only when a pack is due, as a "Getting ready"
    section — a quiet day adds nothing."""
    follows = list_follows(path)
    if not follows:
        return ("You are not following anything yet — say \"follow "
                "<a topic>\" and I will learn about it overnight, "
                "then brief you when you ask.")
    lines = []
    for topic in follows:
        rows = _memory_matches(store, topic)
        if not rows:
            lines.append("- %s: nothing new — I have nothing on this yet."
                         % topic)
            continue
        lines.append("- %s:" % topic)
        for row in rows[-3:]:
            lines.append("  \u2022 %s" % (row.get("text") or ""))
    desk_lines = desk_briefing_lines(today=today, desk_root=desk_root)
    if desk_lines:
        lines.append("")
        lines.extend(desk_lines)
    pack_lines = prep_pack_lines(prep_packs)
    if pack_lines:
        lines.append("")
        lines.extend(pack_lines)
    return "\n".join(lines)


def desk_briefing_lines(today=None, desk_root=None):
    """The desk's lines for the morning briefing: overdue
    invoices and open loops, each with its evidence. Empty
    when the desk has nothing to report -- a quiet desk says
    nothing. Never raises."""
    try:
        from tools import desk as deskmod
        from datetime import date as _date
        day = today or _date.today().isoformat()
        overdue = deskmod.overdue_invoices(day, desk_root)
        loops = deskmod.list_loops("open", desk_root)
        if not overdue and not loops:
            return []
        lines = ["Business desk:"]
        if overdue:
            total = sum((deskmod._money(i.get("total"))
                         for i in overdue), deskmod.Decimal("0.00"))
            lines.append("- %d invoice(s) overdue, totalling %s:" % (
                len(overdue), deskmod.format_money(total)))
            for inv in overdue:
                lines.append("  \u2022 %s -- %s, %s, due %s." % (
                    inv["number"], inv.get("contact_name", ""),
                    deskmod.format_money(inv.get("total", "0")),
                    inv.get("due_date", "")))
        if loops:
            lines.append("- %d open loop(s):" % len(loops))
            for loop in loops[:5]:
                lines.append("  \u2022 %s: %s (evidence: %s)" % (
                    loop.get("person", ""), loop.get("promise", ""),
                    loop.get("evidence", "") or "none recorded"))
        return lines
    except Exception:
        return []


def handle_briefing_command(store, text, path=None):
    """Answer a briefing turn, or return None when the turn is
    not a briefing turn. Returns (handled, reply)."""
    kind, topic = parse_briefing_command(text)
    if kind == "follow":
        _added, msg = add_follow(topic, path)
        return True, msg
    if kind == "unfollow":
        _removed, msg = remove_follow(topic, path)
        return True, msg
    if kind == "brief":
        return True, generate_briefing(store, path)
    return False, ""
