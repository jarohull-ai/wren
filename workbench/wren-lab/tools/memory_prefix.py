"""Deterministic (Layer 1) contextual prefixes for Wren PC memory rows
(Stage 1, automation design pass §2 "Memory, storage move").

A memory row on its own is context-free: "Sam likes blueberry
bread" does not say which Sam, when it was learned, or what it
came from — so the embedding of that bare sentence is ambiguous
and the keyword leg has only the row's own words to match on.
A contextual prefix is a short situating paragraph rendered when
the row is stored and glued to the front of it before it is
embedded and indexed:

    This is about Sam — the owner's girlfriend — from 2026-11-08.
    Kind: semantic. Source: owner turn.
    Sam likes blueberry bread.

Layer 1 is DETERMINISTIC: the prefix is rendered from fields the
row already carries (person + relationship, date, category,
source, project). The same row always renders the same prefix —
no model is ever called in this path, so a prefix cannot invent
anything. (Layer 2 — a model-written situating clause — is a
later stage, only if the suite shows a gap; it is not built
here.)

Where the prefix is used:
  * the FTS5 index indexes it, so the person's name, the date,
    the kind and the source become searchable terms on every row;
  * the vector leg embeds prefix + text as one vector, so the
    meaning search sees the context too;
  * it is derived data only — stored in the `prefix` column, never
    shown to the owner as something they said, and rebuildable at
    any time from the row itself. Rebuilding the prefix for a row
    whose stored prefix is stale invalidates its stored embedding
    (the vector was made from the old prefix + text).

Prefix budget: MiniLM truncates at 256 tokens. A prefix is capped
at roughly 50 tokens (about 200 characters): on a long row the
prefix never eats the context the row itself needs. Rows are
short (a sentence or two), so in practice the cap never bites.

Pure Python, stdlib only. Never raises.
"""

import re

# Rough token proxy (~4 chars per token), same convention as the
# profile-block cap in tools/memory_tiers.py.
MAX_PREFIX_CHARS = 200


def _clean(value):
    """One field's worth of prefix text: single-spaced, no newlines,
    capped so one wild field cannot eat the whole prefix."""
    text = " ".join(str(value or "").split())
    return text[:80]


def _project_of(row):
    """The project a row belongs to, if any. Project digests carry
    topic "project:<slug>"; nothing else names a project on the
    row itself."""
    topic = (row or {}).get("topic") or ""
    if topic.startswith("project:"):
        slug = topic[len("project:"):].strip()
        return slug or None
    return None


def _person_of(row):
    """The person a row is about, if the row itself says so: the
    `person` field on person facts, or the topic of a relationship
    row ("User's girlfriend is Sam" carries topic "Sam" and
    relation "girlfriend"). A plain topic word is NOT a person —
    "The Neon Owls" is a band, not someone — so a row with no
    person/relation field names no person here."""
    row = row or {}
    person = (row.get("person") or "").strip()
    if person:
        return person
    if row.get("relation"):
        topic = (row.get("topic") or "").strip()
        if topic:
            return topic
    return None


def render_prefix(row):
    """The deterministic contextual prefix for one memory row, or
    "" when the row carries nothing to situate it with (a row
    always has a date, a kind and a source, so in practice the
    prefix is never empty). Pure function of the row dict: the
    same row renders the same prefix every time."""
    if not isinstance(row, dict):
        return ""
    parts = []
    person = _person_of(row)
    relation = (row.get("relation") or "").strip()
    date = ((row.get("created") or row.get("valid_from") or "")
            .strip())
    about = None
    if person:
        about = "This is about %s" % _clean(person)
        if relation:
            about += " — the owner's %s —" % _clean(relation)
    if date:
        if about:
            about += " from %s." % _clean(date)
        else:
            about = "From %s." % _clean(date)
    elif about:
        about += "."
    if about:
        parts.append(about)
    kind = (row.get("kind") or "").strip()
    source = (row.get("source") or "").strip()
    project = _project_of(row)
    details = []
    if kind:
        details.append("Kind: %s" % _clean(kind))
    if source:
        details.append("Source: %s" % _clean(source))
    if project:
        details.append("Project: %s" % _clean(project))
    if details:
        parts.append(". ".join(details) + ".")
    prefix = " ".join(parts)
    if len(prefix) > MAX_PREFIX_CHARS:
        prefix = prefix[:MAX_PREFIX_CHARS].rsplit(" ", 1)[0] + "…"
    return prefix


def prefixed_text(row):
    """The text the vector leg embeds and the FTS index sees for
    the row's own words: prefix + row text, or the bare text when
    there is no prefix."""
    if not isinstance(row, dict):
        return ""
    prefix = (row.get("prefix") or "").strip()
    if not prefix:
        prefix = render_prefix(row)
    text = (row.get("text") or "").strip()
    if not prefix:
        return text
    if not text:
        return prefix
    return prefix + " " + text


def rebuild_prefixes(store):
    """Re-render the prefix of every row in a store dict, in place.
    Returns (changed, total): how many rows got a different prefix
    than the one they carried. A changed prefix means the row's
    stored embedding (if any) was made from the old prefix + text
    and must be re-embedded — callers that persist embeddings
    invalidate on a changed prefix. Never raises."""
    if not isinstance(store, dict):
        return 0, 0
    changed = 0
    total = 0
    for row in store.get("rows", []):
        if not isinstance(row, dict):
            continue
        total += 1
        try:
            new = render_prefix(row)
        except Exception:
            continue
        if row.get("prefix") != new:
            row["prefix"] = new
            changed += 1
    return changed, total


__all__ = ["render_prefix", "prefixed_text", "rebuild_prefixes",
           "MAX_PREFIX_CHARS"]
