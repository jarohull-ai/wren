"""Message delivery (V40.10).

Bunny, Dec 7: Wren remembers a message but does NOT deliver it —
not reliably, and not to the right person. There was no delivery
mechanism at all: "Tell Violet dinner is at 7" was stored as a
plain semantic memory row (no recipient, no delivered flag) and
delivery was left to retrieval luck — retrieved for one wording,
missed for another, leaked to the wrong person (Sam got Violet's
message). Online messages from a chatter never reached the owner
at all: they sat unhandled in a separate queue the owner's chat
never read. See ~/workspace/message-delivery-test/SUMMARY.md.

The smallest mechanism that makes it work:

- A "message for X" record: recipient + exact words + from whom
  + stored time + delivered/declined flag (+ reason when
  declined). Store: ``self/messages.json`` — a small JSON list
  next to the action ledger (``self/action_ledger.json``), the
  same shape as the saved-pictures registry
  (``self/pictures.json``). NOT a forever-memory row: a plain
  semantic row has no recipient field and no done-flag, and
  the Dec 7 test proved that shape cannot deliver. The record
  itself is the memory — delivered and declined entries stay
  in the file with their status, so nothing is ever lost.
- A door: "tell <name> <words>" claims the turn
  deterministically, stores the message, confirms plainly.
- A delivery check: when the named person arrives or speaks,
  their undelivered messages go at the TOP of the brain's
  prompt — not through general retrieval. After the brain
  replies, the reply is checked for the message's words: said
  it means delivered (marked once-only, recorded in the action
  ledger); a plain refusal to pass it on means declined, with
  the reason taken from the reply itself. Anything else leaves
  the message waiting.
- The same check for the owner at conversation start, fed by
  the online queues: unhandled Discord/Telegram inbox rows
  saying "tell <owner> ..." are imported as messages for the
  owner, labelled with who they are from. The import reads the
  inbox files (``self/discord_inbox.json`` /
  ``self/telegram_inbox.json``) — the durable record of the
  same messages that sit in the live-room decider queue
  (``self/live_room.json``). No new queue is invented, and no
  live connection is built here.
- A "what's pending" list: "what messages are waiting?" — so
  nothing is silently lost. Delivered messages are hidden;
  declined ones stay listed with their reason.

Delivery policy (Bunny, Dec 7 ~17:32 CST): delivery is
DISCRETIONARY, not mandatory — like any other person. If Wren
likes/trusts the sender, it can deliver. If it does not trust
the sender, it does not have to. It MUST remember the message,
the decision not to deliver, and why, so it can explain when
asked. A declined delivery is itself a recorded decision in
the same record (declined flag + reason), not a separate hidden
place. Reconciled with the no-refusals law: there is no
hardcoded refusal wall and no block list here — the brain
decides from the stored facts, in its own words, and the
decision (deliver or decline, with the reason) is what gets
recorded. The only deterministic decline is the owner telling
Wren not to deliver ("don't deliver that message to Violet").

Forgot-to-tell (Bunny, Dec 7 ~17:33 CST): if Wren forgets
something but comes across it later, it says so honestly and
brings it up. The pending-messages list is the find source —
a forgotten item stays findable there (pending, or declined
with its reason) until it is delivered.

Stdlib only. Never raises: a corrupt store reads as empty, a
failed write is a silent no-op (the caller still did the
action; the record is best-effort, never a reason to fail the
action itself). Same discipline as the action ledger.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STORE_NAME = "messages.json"
MAX_WORDS_CHARS = 500
MAX_REASON_CHARS = 200

_STOPWORDS = {
    "a", "an", "the", "of", "to", "is", "it", "on", "in", "and",
    "for", "my", "me", "that", "this", "what", "was", "are", "be",
    "please", "just", "so", "at", "by", "with", "from", "you", "your",
    "i", "he", "she", "we", "they", "him", "her", "them", "us",
    "will", "would", "can", "could", "should", "do", "does", "did",
    "have", "has", "had", "am", "were", "been", "being", "as", "if",
    "or", "but", "not", "no", "yes", "when", "where", "who", "how",
    "there", "here", "then", "than", "too", "very",
}

_REFUSAL_PHRASES = (
    "not going to pass",
    "not passing",
    "won't pass",
    "will not pass",
    "not going to deliver",
    "not delivering",
    "won't deliver",
    "will not deliver",
    "i'm not telling",
    "i am not telling",
    "not going to tell",
    "won't tell",
    "will not tell",
)


# --- Storage -------------------------------------------------------------


def store_path(base=None):
    """Path of the messages store."""
    try:
        root = Path(base) if base else BASE
    except Exception:
        root = BASE
    return root / "self" / STORE_NAME


def load(base=None):
    """All message records, oldest first. Corrupt/missing reads
    as []."""
    try:
        path = store_path(base)
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return [row for row in data
                if isinstance(row, dict) and row.get("recipient")
                and row.get("words")]
    except Exception:
        return []


def _save(base, entries):
    """Atomic write (tmp + replace). Returns True on success."""
    try:
        path = store_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:
        return False


def _next_id(entries):
    next_id = 1
    for row in entries:
        try:
            next_id = max(next_id, int(row.get("id") or 0) + 1)
        except Exception:
            pass
    return next_id


def _norm(name):
    return " ".join(str(name or "").split()).lower()


# --- Store a message -----------------------------------------------------


def store_message(recipient, words, sender="owner", source="chat",
                  recipient_kind=None, at=None, base=None,
                  source_id=None):
    """Store one message for later delivery. ``recipient`` is a
    person's name, a task name, or the owner's name;
    ``recipient_kind`` is "person" (default), "task", or
    "owner". ``sender`` is who asked for it; ``source`` is
    where it came from ("chat", "discord", "telegram").
    Returns the entry dict, or None when nothing could be
    stored (no recipient, no words, or the write failed).
    Never raises."""
    try:
        recipient = " ".join(str(recipient or "").split()).strip(" .!?'\"")
        words = " ".join(str(words or "").split()).strip()
        if not recipient or not words:
            return None
        words = words[:MAX_WORDS_CHARS]
        kind = (recipient_kind or "person").strip().lower()
        if kind not in ("person", "task", "owner"):
            kind = "person"
        if kind == "owner" and _norm(recipient) == "owner":
            recipient = "owner"
        entries = load(base)
        entry = {
            "id": _next_id(entries),
            "recipient": recipient,
            "recipient_kind": kind,
            "words": words,
            "sender": " ".join(str(sender or "owner").split()) or "owner",
            "source": (source or "chat").strip() or "chat",
            "at": at if at is not None else time.time(),
            "status": "pending",
            "delivered_at": None,
            "declined_at": None,
            "declined_reason": "",
            "source_id": source_id or "",
        }
        entries.append(entry)
        _save(base, entries)
        return entry
    except Exception:
        return None


# --- Find pending --------------------------------------------------------


def pending_all(base=None):
    """All undelivered, not-declined messages, oldest first."""
    try:
        return [row for row in load(base)
                if row.get("status") == "pending"]
    except Exception:
        return []


def pending_for(name, base=None):
    """Undelivered messages for one named person — that person
    ONLY. A case-insensitive exact name match: Sam never gets
    Violet's message (the Dec 7 failure was general retrieval
    returning the wrong person's row). Never raises."""
    try:
        want = _norm(name)
        if not want:
            return []
        return [row for row in pending_all(base)
                if row.get("recipient_kind") == "person"
                and _norm(row.get("recipient")) == want]
    except Exception:
        return []


def pending_for_owner(base=None, owner_names=None):
    """Undelivered messages for the owner: kind "owner", or a
    recipient that is one of the owner's told names (or the
    literal "owner"). Never raises."""
    try:
        names = {_norm(n) for n in (owner_names or []) if _norm(n)}
        names.add("owner")
        out = []
        for row in pending_all(base):
            if row.get("recipient_kind") == "owner":
                out.append(row)
            elif (_norm(row.get("recipient")) in names
                  and row.get("recipient_kind") == "person"):
                out.append(row)
        return out
    except Exception:
        return []


def pending_for_task(task, base=None):
    """Undelivered messages stored for a task — the task-info
    path: the message surfaces when the task comes up, not
    when a person arrives. Matches the task name exactly, or
    when one contains the other ("garden" / "the garden").
    Never raises."""
    try:
        want = _norm(task)
        if not want:
            return []
        out = []
        for row in pending_all(base):
            if row.get("recipient_kind") != "task":
                continue
            got = _norm(row.get("recipient"))
            if got == want or want in got or got in want:
                out.append(row)
        return out
    except Exception:
        return []


def declined_all(base=None):
    """Messages Wren decided not to deliver, oldest first —
    with their reasons, so the decision can be explained when
    asked. Never raises."""
    try:
        return [row for row in load(base)
                if row.get("status") == "declined"]
    except Exception:
        return []


def forgot_to_tell_candidates(base=None, owner_names=None):
    """Forgot-to-tell candidates for the thinker picker
    (V40.10, Gate 2 — speak up): things Wren meant to tell
    the owner but has not yet. Oldest first, one per entry.
    Two kinds: (1) a pending message FOR THE OWNER — someone
    left a message for Bunny and Wren has not told her yet;
    (2) a declined message — Wren decided not to pass one on,
    and the owner should know it decided that, and why. A
    pending message for someone ELSE is not a candidate here
    — it is for them when they arrive, not for the owner now.
    Each candidate is {"text", "topic", "facts", "entry_id",
    "kind"} — the text is the honest admission plus the
    message, the facts are what the brain phrases in its own
    words. Never raises; [] when there is nothing to tell."""
    try:
        out = []
        for row in pending_for_owner(base, owner_names):
            words = (row.get("words") or "").strip()
            if not words:
                continue
            sender = (row.get("sender") or "someone").strip()
            out.append({
                "text": ("I forgot to tell you — %s left a message "
                         "for you: %s" % (sender, words)),
                "topic": "a message I forgot to tell you about",
                "facts": ["I meant to tell you this and did not "
                          "get to it yet: %s left a message for "
                          "you: %s" % (sender, words)],
                "entry_id": row.get("id"),
                "kind": "pending_for_owner"})
        for row in declined_all(base):
            words = (row.get("words") or "").strip()
            recipient = (row.get("recipient") or "someone").strip()
            reason = (row.get("declined_reason") or "").strip() \
                or "I did not trust it enough to pass on"
            out.append({
                "text": ("I decided not to pass on a message for "
                         "%s, because %s. The message was: %s"
                         % (recipient, reason, words)),
                "topic": "a message I decided not to pass on",
                "facts": ["I decided not to pass on a message for "
                          "%s, because %s. The message was: %s"
                          % (recipient, reason, words)],
                "entry_id": row.get("id"),
                "kind": "declined"})
        return out
    except Exception:
        return []


def _task_names_in_text(text, base=None):
    """Task names (of pending task messages) mentioned in
    ``text`` — the task-info trigger. A task matches when its
    name appears in the turn, or one of its longer content
    words does. Never raises."""
    try:
        lowered = " " + (text or "").lower() + " "
        found = []
        for row in pending_all(base):
            if row.get("recipient_kind") != "task":
                continue
            name = _norm(row.get("recipient"))
            if not name:
                continue
            if (" %s " % name) in lowered:
                found.append(name)
                continue
            words = [w for w in re.findall(r"[a-z0-9]+", name)
                     if w not in _STOPWORDS and len(w) > 3]
            if any((" %s " % w) in lowered for w in words):
                found.append(name)
        return found
    except Exception:
        return []


# --- The delivery block (top of the brain prompt) ------------------------


def delivery_block(entries, addressee):
    """Undelivered messages as a brain-prompt block. The block
    goes at the TOP of the prompt (prepended last, so no later
    block rebuilds over it) — not through general retrieval.
    It names the sender, quotes the exact words, and says
    plainly that delivery is Wren's own decision: deliver in
    its own words, or leave it waiting if it chooses not to.
    Returns "" when there is nothing to deliver. Never
    raises."""
    try:
        entries = [row for row in (entries or [])
                   if row.get("status") == "pending"]
        if not entries:
            return ""
        label = (addressee or "").strip() or "you"
        lines = ["Messages waiting for %s — say them now, in your "
                 "own words, as part of what you say:" % label]
        for row in entries:
            lines.append('- From %s: "%s"'
                         % (row.get("sender") or "someone",
                            row.get("words") or ""))
        lines.append(
            "You decide whether to deliver each one, like any "
            "other person would. If you trust the sender, pass "
            "it on. If you do not trust the sender, or do not "
            "want to be involved, just do not say it — it stays "
            "waiting, and you can explain why later if asked.")
        return "\n".join(lines)
    except Exception:
        return ""


def delivery_for_turn(text, speaker_name=None, speaker_is_owner=False,
                      base=None, owner_names=None, reply_to_name=None):
    """The delivery check for one talk turn. Returns
    (block, shown_entries): the prompt block ("" when nothing
    is waiting) and the entries it carries, so the caller can
    settle them against the brain's reply afterwards.

    - A named person speaking (or being answered, via
      ``reply_to_name``) gets THEIR messages only — never
      anyone else's.
    - The owner gets the owner's messages (which pulls the
      online queues in first — see owner_start_block) plus
      any task message whose task is named in this turn.
    - A guest turn gets only the task messages its words
      name. Never raises."""
    try:
        text = text or ""
        shown = []
        owner = bool(speaker_is_owner)
        addressee = (reply_to_name or speaker_name or "").strip()
        if owner:
            block, block_entries = owner_start_block(base, owner_names)
            shown.extend(block_entries)
            task_block, task_entries = _task_block(text, base)
            if task_block:
                shown.extend(task_entries)
                block = (block + "\n\n" + task_block) if block \
                    else task_block
            return block, shown
        if addressee and _norm(addressee) not in ("", "guest", "owner"):
            person_entries = pending_for(addressee, base)
            shown.extend(person_entries)
            block = delivery_block(person_entries, addressee)
            task_block, task_entries = _task_block(text, base)
            if task_block:
                shown.extend(task_entries)
                block = (block + "\n\n" + task_block) if block \
                    else task_block
            return block, shown
        task_block, task_entries = _task_block(text, base)
        return task_block, list(task_entries)
    except Exception:
        return "", []


def _task_block(text, base=None):
    """The task-info block for this turn: pending messages for
    tasks named in ``text``. Returns (block, entries)."""
    try:
        entries = []
        for name in _task_names_in_text(text, base):
            entries.extend(pending_for_task(name, base))
        if not entries:
            return "", []
        lines = ["Something to bring up about a task — say it in "
                 "your own words when it fits what is being talked "
                 "about:"]
        for row in entries:
            lines.append('- About %s, from %s: "%s"'
                         % (row.get("recipient") or "a task",
                            row.get("sender") or "someone",
                            row.get("words") or ""))
        return "\n".join(lines), entries
    except Exception:
        return "", []


def owner_start_block(base=None, owner_names=None):
    """The owner-at-conversation-start check: pull the online
    queues in first, then the owner's pending messages as a
    prompt block. Returns (block, shown_entries). The talk
    paths have no conversation-start signal, so this runs on
    owner turns: the first owner turn of a conversation IS
    the start, and a still-waiting message keeps surfacing
    until it is delivered or declined. Never raises."""
    try:
        try:
            import_online_for_owner(base, owner_names)
        except Exception:
            pass
        entries = pending_for_owner(base, owner_names)
        return delivery_block(entries, "you"), list(entries)
    except Exception:
        return "", []


# --- Online queues: Discord / Telegram inboxes ---------------------------


def _owner_name_pattern(owner_names):
    """Regex alternation for the owner's names, for "tell
    <owner> ..." rows. Bare "tell me ..." is NOT a message
    for the owner — it is a request to Wren ("tell me a
    joke") — so "me" is never in the pattern; only a told
    owner name, or the literal "the owner". Never raises."""
    try:
        names = sorted({_norm(n) for n in (owner_names or [])
                        if _norm(n)}, key=len, reverse=True)
        parts = [re.escape(n) for n in names]
        parts.append(r"the owner")
        return r"(?:%s)" % "|".join(parts)
    except Exception:
        return r"the owner"


def import_online_for_owner(base=None, owner_names=None):
    """Import unhandled Discord/Telegram inbox rows that are
    messages FOR the owner ("tell <owner> ...") into the
    messages store, labelled with who they are from. The
    inbox files are the durable record of the same messages
    that sit in the live-room decider queue — the import
    reads them, it does not invent a queue. Each imported
    row is marked handled in its inbox AND in the live room,
    so it is delivered once, through the owner's chat, and
    never also answered in the room. A row already imported
    (same source_id) is skipped. Returns the imported
    entries. Never raises."""
    try:
        pattern = re.compile(
            r"\btell\s+%s\b\s*(?:that\s+)?(.+)$"
            % _owner_name_pattern(owner_names), re.I)
        imported = []
        for source, inbox_name in (
                ("discord", "discord_inbox.json"),
                ("telegram", "telegram_inbox.json")):
            try:
                path = (Path(base) if base else BASE) / "self" / inbox_name
                if not path.is_file():
                    continue
                rows = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(rows, list):
                    continue
            except Exception:
                continue
            for row in rows:
                if not isinstance(row, dict) or row.get("handled"):
                    continue
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                m = pattern.search(text)
                if not m:
                    continue
                words = (m.group(1) or "").strip()
                if not words:
                    continue
                live_id = row.get("live_id")
                source_id = "%s:%s" % (
                    source,
                    live_id if live_id is not None
                    else row.get("message_id") or "")
                if not live_id and not row.get("message_id"):
                    source_id = "%s:%s:%s" % (
                        source, row.get("author") or "someone", words)
                if any(r.get("source_id") == source_id
                       for r in load(base) if r.get("source_id")):
                    continue
                entry = store_message(
                    "owner", words,
                    sender=(row.get("author") or "someone").strip(),
                    source=source, recipient_kind="owner",
                    at=row.get("received_at"), base=base,
                    source_id=source_id)
                if entry is None:
                    continue
                imported.append(entry)
                try:
                    if source == "discord":
                        from tools import discord as _dmod
                        _dmod._mark_inbox_handled(
                            live_id, reply="Stored as a message for "
                            "the owner.", base=base)
                    else:
                        from tools import telegram as _tmod
                        _tmod._mark_inbox_handled(
                            live_id, reply="Stored as a message for "
                            "the owner.", base=base)
                except Exception:
                    pass
                try:
                    if live_id is not None:
                        from tools import live_room as _live
                        _live.mark_handled(
                            live_id,
                            reply="Stored as a message for the owner.",
                            path=(Path(base) / "self" / "live_room.json")
                            if base else None)
                except Exception:
                    pass
        return imported
    except Exception:
        return []


# --- Settling: delivered / declined --------------------------------------


def _content_words(text):
    """Lowercased content words (no stopwords). Numbers stay —
    "dinner is at 7" is about the 7."""
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if w not in _STOPWORDS]


def reply_delivers(reply, words):
    """Did the brain's reply actually say the message? At
    least half the message's content words must appear in
    the reply, and at least two of them when the message has
    two or more — one shared word ("dinner" for "dinner is
    at 7") is not a delivery. A paraphrase counts when it
    keeps enough of the words as written. Never raises."""
    try:
        want = _content_words(words)
        if not want:
            return False
        got = set(re.findall(r"[a-z0-9]+", (reply or "").lower()))
        hit = sum(1 for w in want if w in got)
        return hit >= min(2, len(want)) and hit * 2 >= len(want)
    except Exception:
        return False


def _refusal_reason(reply, entry):
    """The reason when the brain plainly refuses to pass a
    message on: the sentence carrying the refusal phrase,
    capped. None when the reply carries no plain refusal.
    Never raises."""
    try:
        lowered = (reply or "").lower()
        if not any(p in lowered for p in _REFUSAL_PHRASES):
            return None
        name = _norm(entry.get("recipient"))
        if name and name not in lowered \
                and "that message" not in lowered \
                and "that one" not in lowered:
            return None
        for sentence in re.split(r"(?<=[.!?])\s+", reply or ""):
            if any(p in sentence.lower() for p in _REFUSAL_PHRASES):
                return " ".join(sentence.split())[:MAX_REASON_CHARS]
        return "Wren chose not to pass it on."
    except Exception:
        return None


def _record_ledger(base, entry, action, canonical, did, source):
    """One action-ledger entry for a delivery decision, using
    the ledger's existing record API as-is. Best-effort;
    never raises."""
    try:
        from tools import action_ledger as _ledger
        _ledger.record(
            base, action=action, canonical=canonical,
            did=did, for_whom=entry.get("recipient") or "owner",
            context="", source=source, outcome="ok")
    except Exception:
        pass


def mark_delivered(entry_id, base=None, via="brain"):
    """Mark one message delivered (once-only). Records the
    delivery in the action ledger. Returns the entry, or
    None when it was not pending. Never raises."""
    try:
        entries = load(base)
        for row in entries:
            if int(row.get("id") or 0) == int(entry_id) \
                    and row.get("status") == "pending":
                row["status"] = "delivered"
                row["delivered_at"] = time.time()
                _save(base, entries)
                _record_ledger(
                    base, row, "deliver_message",
                    "deliver a message to %s" % row.get("recipient"),
                    "Delivered %s's message to %s: %s"
                    % (row.get("sender"), row.get("recipient"),
                       (row.get("words") or "")[:120]),
                    source="asked")
                return row
        return None
    except Exception:
        return None


def decline(entry_id, reason, base=None, by="own"):
    """Record a decision NOT to deliver a message, with the
    reason — the decision itself is the record, in the same
    entry as a delivery would be. Records the decline in
    the action ledger. Returns the entry, or None when it
    was not pending. Never raises."""
    try:
        reason = " ".join(str(reason or "").split())[:MAX_REASON_CHARS] \
            or "Wren chose not to pass it on."
        entries = load(base)
        for row in entries:
            if int(row.get("id") or 0) == int(entry_id) \
                    and row.get("status") == "pending":
                row["status"] = "declined"
                row["declined_at"] = time.time()
                row["declined_reason"] = reason
                _save(base, entries)
                _record_ledger(
                    base, row, "decline_message",
                    "decide not to deliver a message to %s"
                    % row.get("recipient"),
                    "Chose not to deliver %s's message to %s: %s"
                    % (row.get("sender"), row.get("recipient"), reason),
                    source="asked" if by == "owner" else "own")
                return row
        return None
    except Exception:
        return None


def settle_after_reply(reply, shown, base=None):
    """Settle the messages shown in this turn's prompt against
    the brain's reply: said it means delivered (marked
    once-only, ledgered); a plain refusal to pass it on
    means declined, with the reason from the reply itself;
    anything else leaves it waiting. Returns a list of
    (id, new_status) for the messages that settled. Never
    raises."""
    try:
        settled = []
        for entry in shown or []:
            if not isinstance(entry, dict):
                continue
            entry_id = entry.get("id")
            if entry_id is None:
                continue
            if reply_delivers(reply, entry.get("words") or ""):
                if mark_delivered(entry_id, base=base) is not None:
                    settled.append((entry_id, "delivered"))
                continue
            reason = _refusal_reason(reply, entry)
            if reason:
                if decline(entry_id, reason, base=base,
                          by="own") is not None:
                    settled.append((entry_id, "declined"))
        return settled
    except Exception:
        return []


# --- "What's pending" ----------------------------------------------------


def list_pending_text(recipient=None, base=None):
    """The deterministic pending list: every undelivered
    message (optionally just one person's), oldest first,
    with who it is from and when — plus declined messages
    with their reasons, so a forgotten or refused item stays
    findable. Delivered messages are hidden: delivered means
    done. Never raises."""
    try:
        if recipient:
            rows = pending_for(recipient, base)
            seen = {r.get("id") for r in rows}
            # An owner-kind entry addressed to this name by name
            # (stored as "owner" when the door knew the name) is
            # theirs too — pending_for only covers person-kind.
            rows = rows + [r for r in pending_for_owner(
                base, [recipient]) if r.get("id") not in seen]
            rows = rows + [r for r in declined_all(base)
                           if _norm(r.get("recipient")) == _norm(recipient)
                           and r.get("id") not in
                           {x.get("id") for x in rows}]
            label = "for %s" % recipient.strip()
        else:
            rows = pending_all(base)
            rows = rows + [r for r in declined_all(base)
                           if r.get("id") not in
                           {x.get("id") for x in rows}]
            label = ""
        lines = []
        waiting = [r for r in rows if r.get("status") == "pending"]
        if waiting:
            lines.append("Messages waiting%s:"
                         % (" " + label if label else ""))
            for row in waiting:
                lines.append('- To %s, from %s (%s): "%s"'
                             % (row.get("recipient"),
                                row.get("sender") or "someone",
                                time.strftime(
                                    "%b %d %H:%M",
                                    time.localtime(
                                        float(row.get("at") or 0))),
                                row.get("words") or ""))
        declined = [r for r in rows if r.get("status") == "declined"]
        if declined:
            lines.append("Decided not to deliver:")
            for row in declined:
                lines.append('- To %s, from %s: "%s" — %s'
                             % (row.get("recipient"),
                                row.get("sender") or "someone",
                                row.get("words") or "",
                                row.get("declined_reason") or "no reason given"))
        if not lines:
            if recipient:
                return ("There are no messages waiting for %s."
                        % recipient.strip())
            return "There are no messages waiting."
        return "\n".join(lines)
    except Exception:
        return "I could not list the waiting messages."


# --- Chat door ------------------------------------------------------------

_NAME = r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})"
# NOTE: these are compiled WITHOUT re.I on purpose — with re.I,
# [A-Z] matches lowercase too, and the name group swallows the
# words ("Violet that dinner" as the name). The verbs carry
# their own case variants instead.
_TELL_RES = (
    re.compile(r"\b[Tt]ell\s+%s\s+(?:[Tt]hat\s+)?(.+)$" % _NAME),
    re.compile(r"\b[Ll]eave\s+(?:a\s+)?[Mm]essage\s+[Ff]or\s+%s\s*:?\s+(.+)$"
               % _NAME),
)
_TASK_LEAVE_RE = re.compile(
    r"\b[Ll]eave\s+(?:a\s+)?[Mm]essage\s+[Ff]or\s+(?:[Tt]he\s+)?"
    r"([a-z][\w'’\-]*(?: [a-z][\w'’\-]*){0,2})\s*:?\s+(.+)$")
_REMEMBER_FOR_RE = re.compile(
    r"\b[Rr]emember\s+[Tt]his\s+[Ff]or\s+(?:[Tt]he\s+)?"
    r"([a-z][\w'’\-]*(?: [a-z][\w'’\-]*){0,2})\s*:?\s+(.+)$")
_LIST_RES = (
    re.compile(r"\bwhat\s+messages\s+are\s+(?:waiting|pending)"
               r"(?:\s+for\s+(.+?))?\s*\??$", re.I),
    re.compile(r"\bdo\s+i\s+have\s+any\s+messages\s*(?:waiting)?"
               r"(?:\s+for\s+(.+?))?\s*\??$", re.I),
    re.compile(r"\bwhat\s+messages\s+do\s+you\s+have"
               r"(?:\s+for\s+(.+?))?\s*\??$", re.I),
    re.compile(r"\blist\s+(?:the\s+)?(?:pending\s+)?messages"
               r"(?:\s+for\s+(.+?))?\s*\??$", re.I),
    re.compile(r"\bany\s+messages\s+(?:waiting\s+)?for\s+(.+?)\s*\??$",
               re.I),
)
_DECLINE_RES = (
    re.compile(r"\b[Dd]o\s*(?:n't|nt| not)\s+(?:[Dd]eliver|[Tt]ell|"
               r"[Pp]ass\s+[Oo]n)"
               r"\s+(?:(?:[Tt]he|[Tt]hat)\s+[Mm]essage\s+)?"
               r"(?:[Tt]o\s+)?%s"
               r"(?:\s+[Bb]ecause\s+(.+))?$" % _NAME),
    re.compile(r"\b[Dd]o\s*(?:n't|nt| not)\s+[Dd]eliver\s+[Tt]hat\s+"
               r"[Mm]essage(?:\s+[Bb]ecause\s+(.+))?$"),
    re.compile(r"\b[Dd]o\s*(?:n't|nt| not)\s+[Tt]ell\s+%s\b" % _NAME),
)
_WHY_RES = (
    re.compile(r"\bwhy\s+(?:didn't|did\s+not|haven't|have\s+not)"
               r"\s+you\s+deliver\b(?:\s+(?:the\s+message\s+)?"
               r"(?:to\s+)?(.+?))?\s*\??$", re.I),
)

_NO_RECIPIENTS = {"me", "us", "him", "her", "them", "everyone",
                  "someone", "anyone", "wren", "it", "that"}


def _negated_before(text, start):
    """Was this "tell" negated ("don't tell ...", "never tell
    ...")? A negated tell is a decline, never a store. Uses
    phrase_match when available, else a plain check. Never
    raises."""
    try:
        from tools import phrase_match as _pm
        return bool(_pm.negated_before(text, start))
    except Exception:
        pass
    try:
        head = (text or "")[:start].lower()
        return bool(re.search(
            r"\b(?:don't|do not|dont|never|please don't)\b\s*$",
            head.strip()))
    except Exception:
        return False


def _sender_for(speaker_name):
    """Who is asking: a named person speaking in the room is
    the sender; the owner (or an unnamed guest) speaks as the
    owner — the CLI is the owner's terminal and the GUI turn
    defaults to her. Never raises."""
    try:
        name = " ".join(str(speaker_name or "").split())
        if name and name.lower() not in ("owner", "guest"):
            return name
        return "owner"
    except Exception:
        return "owner"


def redacted_situation_text(text):
    """The situation record's "what" for a message-store turn
    — "Left a message for Violet." — WITHOUT the message
    words. The situation's "what" is always the last turn's
    text, and it rides in EVERY later prompt: if it kept the
    words ("Tell Violet that dinner is at 7."), the next
    person to arrive (Sam) would read Violet's message in
    "What is going on:" — a leak to the wrong person. The
    redacted form names the recipient only, never the words.
    Returns the redacted line, or None when the turn is not
    a message-store turn. Never raises."""
    try:
        stripped = " ".join(str(text or "").split()).strip()
        if not stripped:
            return None
        for rx in _TELL_RES:
            match = rx.search(stripped)
            if match and not _negated_before(stripped,
                                             match.start()):
                raw = (match.group(1) or "").strip(" .!?'\"")
                if raw and _norm(raw) not in _NO_RECIPIENTS:
                    return "Left a message for %s." % raw
        for rx in (_TASK_LEAVE_RE, _REMEMBER_FOR_RE):
            match = rx.search(stripped)
            if match and not _negated_before(stripped,
                                             match.start()):
                task = _norm(match.group(1))
                if task:
                    return "Left a message for %s." % task
        return None
    except Exception:
        return None


def handle_chat_turn(text, switches=None, base=None, speaker_name=None,
                     owner_names=None):
    """The chat door for message delivery. Returns a reply or
    None (None means "not a message-delivery turn — carry on
    to the brain"). Never raises. No switch gates this: delivery
    is part of talking, and the brain's own discretionary
    judgment (recorded, with a reason) is the gate — not a
    switch, and never a hardcoded block list."""
    try:
        text = (text or "").strip()
        if not text:
            return None
        sender = _sender_for(speaker_name)
        # --- Why didn't you deliver? (declined, with reasons) ---
        for rx in _WHY_RES:
            m = rx.search(text)
            if m:
                who = (m.group(1) or "").strip(" .!?'\"") \
                    if m.lastindex else ""
                declined = declined_all(base)
                if who:
                    declined = [r for r in declined
                                if _norm(r.get("recipient")) == _norm(who)]
                if not declined:
                    return ("I have not decided against delivering "
                            "any message%s — nothing is being held "
                            "back on purpose."
                            % (" to %s" % who if who else ""))
                lines = ["Here is what I decided not to deliver, and why:"]
                for row in declined:
                    lines.append('- To %s, from %s: "%s" — %s'
                                 % (row.get("recipient"),
                                    row.get("sender") or "someone",
                                    row.get("words") or "",
                                    row.get("declined_reason")
                                    or "no reason given"))
                return "\n".join(lines)
        # --- Don't deliver (owner overrules / Wren is told not to) ---
        for rx in _DECLINE_RES:
            m = rx.search(text)
            if m:
                who = ""
                reason = ""
                if m.lastindex:
                    who = (m.group(1) or "").strip(" .!?'\"")
                    if m.lastindex >= 2:
                        reason = (m.group(2) or "").strip(" .!?'\"")
                if who:
                    rows = pending_for(who, base)
                    if not rows:
                        return ("There is no message waiting for %s "
                                "to not deliver." % who)
                    entry = rows[-1]
                else:
                    rows = pending_all(base)
                    if not rows:
                        return "There is no message waiting to not deliver."
                    entry = rows[-1]
                    who = entry.get("recipient")
                reason = reason or "you asked me not to deliver it"
                decline(entry["id"], reason, base=base, by="owner")
                return ('Got it — I will not deliver that message to %s.'
                        % who)
        # --- What's pending ---
        for rx in _LIST_RES:
            m = rx.search(text)
            if m:
                who = ""
                if m.lastindex:
                    who = (m.group(1) or "").strip(" .!?'\"")
                    if who and who.lower() in ("me", "us"):
                        who = ""
                return list_pending_text(who or None, base=base)
        # --- Tell <name> <words> / leave a message for <name> ---
        for rx in _TELL_RES:
            m = rx.search(text)
            if m:
                if _negated_before(text, m.start()):
                    continue
                who = (m.group(1) or "").strip(" .!?'\"")
                words = (m.group(2) or "").strip(" .!?'\"")
                if not who or who.lower() in _NO_RECIPIENTS:
                    continue
                if not words:
                    continue
                entry = store_message(
                    who, words, sender=sender, source="chat",
                    recipient_kind="owner"
                    if _norm(who) in {_norm(n) for n in (owner_names or [])}
                    else "person",
                    base=base)
                if entry is None:
                    return "I could not store that message."
                # The confirmation names the recipient ONLY — it
                # never quotes the message words. The wrapper
                # records every door reply as a situation
                # commitment ("I will ..."), and that commitment
                # rides in EVERY later prompt, including a wrong
                # person's — quoting the words there would leak
                # Violet's message to Sam all over again (the
                # Dec 7 failure, through a different hole). The
                # words live in the record, not in the reply.
                return ('Got it — I will pass that on to %s.'
                        % who)
        # --- Leave a message for a task ("leave a message for the
        # garden: ..."). "Remember this for the garden: ..." is the
        # voice notes' turn in the real talk paths (it runs before
        # the doors) — this pattern only fires for a direct call
        # or when the voice-notes wording was not used.
        for rx in (_TASK_LEAVE_RE, _REMEMBER_FOR_RE):
            m = rx.search(text)
            if m:
                task = (m.group(1) or "").strip(" .!?'\"")
                words = (m.group(2) or "").strip(" .!?'\"")
                if not task or not words:
                    continue
                if task.lower() in _NO_RECIPIENTS:
                    continue
                entry = store_message(
                    task, words, sender=sender, source="chat",
                    recipient_kind="task", base=base)
                if entry is None:
                    return "I could not store that message."
                # Same as the tell confirmation above: the
                # recipient/task only, never the words — the
                # reply is recorded as a situation commitment.
                return ('Got it — I will bring that up when the %s '
                        'comes up.' % task)
        return None
    except Exception:
        return None
