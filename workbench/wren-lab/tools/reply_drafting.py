"""Reply drafting for Wren PC (V15, #12) — send-free.

The owner sets a drafting task in plain words ("when Violet
texts about the coop, draft a reply that says I am busy until
Thursday"). Pasting someone's message drafts a reply in the
owner's voice and stance, labelled as a draft. The app never
sends anything itself — the owner copies the draft and sends
it. This is the send-free half of online engagement, and it
needs no control path at all.

A draft is built from the owner's own words: the task's stance
plus matching memory rows (what the owner likes, wants, has
said before). When there is nothing to ground the draft in,
it says so plainly instead of inventing a stance.

Stdlib only. Never raises.
"""

import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DRAFTS_FILE = BASE / "self" / "reply_drafts.json"

TASK_RE = re.compile(
    r"^\s*(?:when|if)\s+(.+?)\s+(?:texts?|messages?|writes?|asks?)"
    r"(?:\s+about\s+(.+?))?\s*,?\s*draft\s+(?:a\s+)?reply"
    r"(?:\s+(?:that\s+)?says?\s+(.+?))?\s*$", re.I)
DRAFT_RE = re.compile(
    r"\bdraft\s+(?:a\s+)?reply\s*(?:to|for)?\s*:?\s*(.+)$", re.I | re.S)


def _blank():
    return {"tasks": []}


def _load(path=None):
    path = Path(path) if path else DRAFTS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict) or not isinstance(
            data.get("tasks"), list):
        return _blank()
    return data


def _save(data, path=None):
    path = Path(path) if path else DRAFTS_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def parse_task_creation(text):
    """("task", who, about, stance) when the turn sets a drafting
    task, else None. who is the person, about the topic, stance
    what the reply should say."""
    m = TASK_RE.match((text or "").strip())
    if not m:
        return None
    who = (m.group(1) or "").strip()
    about = (m.group(2) or "").strip()
    stance = (m.group(3) or "").strip()
    if not who:
        return None
    return ("task", who, about, stance)


def parse_draft_request(text):
    """The pasted message to draft a reply to, or None.
    Forgiving (Nov 14): politeness around the request lands,
    and a negation before the verb refuses it."""
    from tools import phrase_match as _pm
    stripped = _pm.strip_politeness_keep_case(text or "")
    m = DRAFT_RE.search(stripped)
    if not m:
        return None
    if _pm.negated_before(stripped, m.start()):
        return None
    msg = m.group(1).strip().strip("\"'")
    return msg or None


def create_task(who, about="", stance="", path=None):
    """Record a drafting task. Returns the task dict."""
    data = _load(path)
    task = {"id": len(data["tasks"]) + 1, "who": who,
            "about": about, "stance": stance, "active": True}
    data["tasks"].append(task)
    _save(data, path)
    return task


def list_tasks(path=None):
    return list(_load(path)["tasks"])


def _matching_tasks(message, path=None):
    """Tasks whose person or topic appears in the message."""
    low = (message or "").lower()
    out = []
    for task in list_tasks(path):
        if not task.get("active"):
            continue
        who = (task.get("who") or "").lower()
        about = (task.get("about") or "").lower()
        if (who and who in low) or (about and about in low):
            out.append(task)
    return out


def draft_reply(message, store=None, path=None):
    """Draft a reply to a pasted message. Returns the draft text,
    always labelled as a draft, in the owner's voice and stance.
    Grounded in the matching drafting task and in memory rows
    about the people/topics named; when nothing grounds it, the
    draft says so instead of inventing a stance."""
    message = (message or "").strip()
    if not message:
        return "DRAFT: (nothing to reply to — paste the message first.)"
    tasks = _matching_tasks(message, path)
    stance = ""
    who = ""
    if tasks:
        who = tasks[0].get("who") or ""
        stance = tasks[0].get("stance") or ""
    grounding = []
    if isinstance(store, dict):
        words = set(re.findall(r"[a-z0-9]+", message.lower()))
        for row in store.get("rows", []):
            if row.get("status") != "live":
                continue
            row_words = set(re.findall(
                r"[a-z0-9]+", (row.get("text") or "").lower()))
            if len(words & row_words) >= 2:
                grounding.append(row.get("text") or "")
            if len(grounding) >= 2:
                break
    lines = ["DRAFT — not sent, for you to read and send yourself:"]
    body = ""
    if stance:
        body = stance
    elif grounding:
        body = ("From what you have told me: " + "; ".join(grounding)
                + ".")
    else:
        body = ("I do not have a stance from you on this yet — "
                "tell me what you want the reply to say and I will "
                "draft it in your words.")
    lines.append(body)
    if who:
        lines.append("(Drafting task: reply to %s%s.)"
                     % (who, (" about " + tasks[0].get("about"))
                        if tasks[0].get("about") else ""))
    return "\n".join(lines)


def handle_turn(text, store=None, path=None):
    """Answer a drafting turn, or return None when the turn is
    not a drafting turn. Returns (handled, reply)."""
    parsed = parse_task_creation(text)
    if parsed is not None:
        _kind, who, about, stance = parsed
        create_task(who, about, stance, path)
        return True, ("Drafting task set: when %s writes%s, I will "
                      "draft a reply%s. I never send anything "
                      "myself." % (
                          who,
                          (" about " + about) if about else "",
                          (" saying " + stance) if stance else ""))
    msg = parse_draft_request(text)
    if msg is not None:
        return True, draft_reply(msg, store=store, path=path)
    return False, ""
