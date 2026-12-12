"""The memory graph for Wren PC (Stage 2 S7).

The store is rows. Rows are flat: "Sam likes chess" does not say
WHICH Sam, and two Sams collapse into one name in the people book
and one `person` field on the rows. The graph is the structure on
top of the rows that keeps people apart:

  * person nodes — one per distinct person identity. An identity
    is (first name, qualifier): Sam the brother and Sam from work
    are two nodes, not one name. The qualifier comes only from
    evidence — an introduction ("This is Sam, my brother.",
    "This is Sam from work."), a relation row ("User's brother
    is Sam"), a qualified mention ("Sam from work likes ..."),
    or a people-book note ("brother"). Nothing is invented.
  * fact nodes — one per memory row.
  * place nodes — from "works at" / "lives in" rows.
  * edges — person–fact (about), person–place (works_at,
    lives_in), person–person (attended_with / mentioned_with),
    fact–fact (supersedes). Every edge carries the row id it
    came from, so any edge can be traced back to the owner's
    own words.

Deterministic, stdlib only, no model anywhere in this module.
The graph is DERIVED data, like the contextual prefixes: it is
rebuilt from the rows (and the people book, when given) every
time it is needed, and the nodes/edges tables in the SQLite
store (tools/memory_sqlite.py) are a persisted copy of the same
derivation, never a second source of truth. A stale persisted
copy is rebuilt, never trusted.

The hard rules, from the research:

  * Entity resolution is exact match, then context, then ASK,
    don't guess. A wrong attribution (a fact about one Sam
    attached to another Sam) is worse than silence — the same
    bar as voice separation. A bare name with two identities
    behind it resolves AMBIGUOUS, and the answer layer asks
    "Which Sam — your brother, or Sam from work?" instead of
    picking one silently.
  * No-fade applies to the graph too. A superseded edge stays
    in the graph marked expired, never hard-deleted. The graph
    answers "what is true now" (live edges) and "what was true
    then" (edges valid at a date) as two different questions.
  * Per-person pages are a VIEW built from the graph, not a new
    store: built on demand from live edges, so they are rebuilt
    the moment the evidence changes. Every line cites the row
    it came from, and verify_person_page checks the citation.
  * Values synthesis (what the owner cares about) is re-derived
    in the weekly pass from deterministic signals only —
    repetition and emphasis. Time spent is NOT a signal: no
    time-spent record exists anywhere, so it is not used and
    not claimed.

How retrieval uses the graph (tools/forever_memory.retrieve,
graph_leg=True, gated on the `memory_graph` switch, default
OFF): Personalized PageRank, seeded on the person the question
names, is a THIRD RRF list alongside BM25 and vector — a third
list to fuse, not a replacement for either. And when the
question names one person unambiguously while another person
shares the first name, the other person's rows leave the
candidate pool before fusion: a wrong Sam's facts must not
reach the top 5 by outranking, they must not be candidates at
all. When the question is ambiguous, the graph leg does
nothing — no seed, no scope — and the answer layer asks.
"""

import json
import re
from collections import Counter

# Relation words, the same list the introduction parser uses
# (tools/forever_memory._RELATION_WORDS). Kept as a local copy
# so this module stays stdlib-only with no import of the
# (much larger) forever_memory module; if the list grows there,
# grow it here too.
RELATION_WORDS = (
    "girlfriend", "boyfriend", "wife", "husband", "partner",
    "best friend", "friend", "sister", "brother", "mother",
    "father", "mom", "dad", "daughter", "son", "cousin",
    "fiancee", "fiance", "neighbour", "neighbor", "uncle",
    "aunt", "grandma", "grandad", "grandpa", "grandmother",
    "grandfather", "teacher", "coworker", "colleague", "boss",
    "classmate", "roommate", "niece", "nephew")

# PageRank: the same damping the literature uses, 20 iterations
# (the graph is small; scores settle long before that).
PAGERANK_DAMPING = 0.85
PAGERANK_ITERATIONS = 20

_INTRO_REL_RE = re.compile(
    r"^This is ([A-Z][\w\-']*), my ([a-z]+(?: [a-z]+)?)\.?$", re.I)
_INTRO_FROM_RE = re.compile(
    r"^This is ([A-Z][\w\-']*) from ([a-z]+)\.?$", re.I)
_INTRO_TAIL_RE = re.compile(
    r"^This is ([A-Z][\w\-']*), (?:the )?(.+?)\.?$", re.I)
_REL_ROW_RE = re.compile(
    r"^(?:User's|My) ([a-z]+(?: [a-z]+)?) is ([A-Z][\w\-']*)\.?$",
    re.I)
_REL_ROW_REV_RE = re.compile(
    r"^([A-Z][\w\-']*) is my ([a-z]+(?: [a-z]+)?)\.?$", re.I)
_QUALIFIED_SUBJECT_RE = re.compile(
    r"^([A-Z][\w\-']*) from ([a-z]+)\s", re.I)
_LEADING_NAME_RE = re.compile(r"^([A-Z][\w\-']*)\b")
_WORKS_AT_RE = re.compile(
    r"^([A-Z][\w\-']*) works at (?:the )?(.+?)\.?$", re.I)
_LIVES_IN_RE = re.compile(
    r"^([A-Z][\w\-']*) lives in (?:the )?(.+?)\.?$", re.I)
_AT_PLACE_RE = re.compile(r"\bat (?:the )?(.+?)(?:\.|,|$)", re.I)
_LIKE_ROW_RE = re.compile(r"^([A-Z][\w\-']*) likes?:\s*(.+)$", re.I)


# Words that mark a clause, never a place name ("at a time so
# nothing gets cut off" is a time expression, not a place).
_PLACE_CLAUSE_WORDS = frozenset(
    "so that which who when because if but".split())
# Lone generic words that follow "at" but are not places
# ("at all", "at one", "at night", "at noon"): times,
# quantifiers and deictics, never a place on their own.
# "home" and "work" are left out — they can be places.
_PLACE_GENERIC_WORDS = frozenset(
    "all one time here there once now today tomorrow yesterday "
    "noon night midnight morning evening dawn dusk".split())


def _looks_like_place(phrase):
    """Whether an "at <phrase>" capture is a place at all.
    The capture is greedy — everything after "at" up to a
    period or comma — so it also catches measurements ("at 1
    metre"), time expressions ("at a time so nothing gets cut
    off") and quantifiers ("at all"). Those become place
    nodes, and a one-word one ("all") then links by substring
    to every row containing "small", "wall" or "called" — one
    giant false component the topic walk spreads through for
    every question (Nov 22, retrieval vector-leg build: the
    friend check's "which colour" and "meeting Alex"
    questions both got the same nineteen-row list through
    place:all). A real place is a noun phrase: it does not
    start with a digit, carry a clause word, or reduce to a
    lone generic word."""
    normed = _norm(phrase or "")
    if not normed:
        return False
    if normed[0].isdigit():
        return False
    words = normed.split()
    if _PLACE_CLAUSE_WORDS & set(words):
        return False
    # Drop a leading article, then a lone generic word is not
    # a place ("a time", "the time" — but "the shop" is).
    core = words[1:] if words and words[0] in ("a", "an", "the") \
        else words
    if len(core) == 1 and core[0] in _PLACE_GENERIC_WORDS:
        return False
    return True


def _norm(value):
    return " ".join(str(value or "").lower().split())


def _first(name):
    return _norm(name).split()[0] if _norm(name) else ""


def _person_node_id(first, qualifier):
    first = _norm(first)
    qualifier = _norm(qualifier)
    if qualifier:
        return "person:%s:%s" % (first, qualifier)
    return "person:%s" % first


def _person_label(name, qualifier):
    name = (name or "").strip()
    qualifier = _norm(qualifier)
    if not qualifier:
        return name
    if qualifier in RELATION_WORDS:
        return "%s (%s)" % (name, qualifier)
    return "%s from %s" % (name, qualifier)


def _parse_intro_row(text):
    """("Sam", "brother", True) / ("Sam", "work", False) from an
    introduction row, or None. Only the owner's explicit
    introduction counts — a passing mention never creates an
    identity."""
    text = (text or "").strip()
    m = _INTRO_REL_RE.match(text)
    if m and _norm(m.group(2)) in RELATION_WORDS:
        return m.group(1).strip(), _norm(m.group(2)), True
    m = _INTRO_FROM_RE.match(text)
    if m:
        return m.group(1).strip(), _norm(m.group(2)), False
    m = _INTRO_TAIL_RE.match(text)
    if m:
        tail = _norm(m.group(2))
        if tail in RELATION_WORDS:
            return m.group(1).strip(), tail, True
        if tail.startswith("from "):
            return m.group(1).strip(), tail[len("from "):].strip(), False
        if tail.startswith("my "):
            rel = tail[len("my "):].strip()
            if rel in RELATION_WORDS:
                return m.group(1).strip(), rel, True
    return None


def _parse_relation_row(text):
    """("Sam", "brother") from a relation row, or None."""
    text = (text or "").strip()
    m = _REL_ROW_RE.match(text)
    if m and _norm(m.group(1)) in RELATION_WORDS:
        return m.group(2).strip(), _norm(m.group(1))
    m = _REL_ROW_REV_RE.match(text)
    if m and _norm(m.group(2)) in RELATION_WORDS:
        return m.group(1).strip(), _norm(m.group(2))
    return None


def _identity_from_book_record(record):
    """Identities a people-book record supports. A record named
    "Sam from work" splits the same way. A record whose notes
    name a relation ("brother", "my brother") is THAT person —
    it yields the qualified identity only, never a bare one
    beside it: one record is one person, and a bare "Sam" node
    next to a "Sam (brother)" node would make every bare "Sam"
    question ambiguous against a ghost. A record with no
    relation note yields the bare identity."""
    name = (record or {}).get("name", "") or ""
    name = name.strip()
    if not name:
        return []
    m = re.match(r"^([A-Z][\w\-']*) from ([a-z]+)$", name, re.I)
    if m:
        return [(m.group(1).strip(), _norm(m.group(2)), False)]
    relations = []
    for note in (record or {}).get("notes", []) or []:
        tail = _norm(note)
        if tail.startswith("my "):
            tail = tail[len("my "):].strip()
        if tail in RELATION_WORDS and tail not in relations:
            relations.append(tail)
    if relations:
        return [(name, rel, True) for rel in relations]
    return [(name, "", False)]


def new_graph():
    """An empty graph dict. Indexes (keys starting with "_")
    are rebuilt by index_graph() and never persisted."""
    return {"nodes": [], "edges": [], "_person_by_key": {},
            "_row_person": {}, "_facts_by_person": {},
            "_rows_by_id": {}}


def index_graph(graph):
    """(Re)build the lookup indexes from the node/edge lists.
    Called by build_graph() and by load paths. Never raises.
    _rows_by_id is NOT rebuilt here: it is the store's rows,
    populated by build_graph() (or by the caller for a loaded
    graph) — the persisted nodes/edges carry no row text."""
    graph["_person_by_key"] = {}
    graph["_row_person"] = {}
    graph["_facts_by_person"] = {}
    if "_rows_by_id" not in graph:
        graph["_rows_by_id"] = {}
    try:
        for node in graph.get("nodes", []) or []:
            if node.get("kind") != "person":
                continue
            attrs = node.get("attrs") or {}
            key = (_norm(attrs.get("first")),
                   _norm(attrs.get("qualifier")))
            graph["_person_by_key"][key] = node["id"]
        for edge in graph.get("edges", []) or []:
            if edge.get("kind") in ("about", "works_at", "lives_in"):
                rid = edge.get("evidence_row")
                if rid is not None:
                    graph["_row_person"][rid] = edge.get("from")
                    seen = graph["_facts_by_person"].setdefault(
                        edge.get("from"), [])
                    # One row can carry two edges to the same
                    # person ("about" + "works_at") — it is one
                    # fact, counted once.
                    if rid not in seen:
                        seen.append(rid)
    except Exception:
        pass
    return graph


def _add_node(graph, node_id, kind, label, attrs=None):
    for node in graph["nodes"]:
        if node["id"] == node_id:
            return node
    node = {"id": node_id, "kind": kind, "label": label,
            "attrs": dict(attrs or {})}
    graph["nodes"].append(node)
    return node


def _add_edge(graph, kind, from_id, to_id, status="live",
              valid_from=None, valid_to=None, evidence_row=None):
    edge = {"kind": kind, "from": from_id, "to": to_id,
            "status": status, "valid_from": valid_from or None,
            "valid_to": valid_to or None,
            "evidence_row": evidence_row}
    graph["edges"].append(edge)
    return edge


def _ensure_person(graph, name, qualifier, is_relation=False):
    """The person node for one identity, created when the
    evidence names it. The node carries the relation when the
    qualifier is one."""
    first = _first(name)
    qualifier = _norm(qualifier)
    node_id = _person_node_id(first, qualifier)
    attrs = {"name": (name or "").strip(), "first": first,
             "qualifier": qualifier,
             "relation": qualifier if qualifier in RELATION_WORDS
             else None}
    node = _add_node(graph, node_id, "person",
                     _person_label(name, qualifier), attrs)
    graph["_person_by_key"][(first, qualifier)] = node_id
    return node


def _identities_for_first(graph, first):
    first = _norm(first)
    out = []
    for (f, q), node_id in sorted(graph["_person_by_key"].items()):
        if f == first:
            out.append((node_id, q))
    return out


def _row_subject(row):
    """(first name, qualifier or None) the row is about, from
    the row's own words: the person field, a qualified subject
    ("Sam from work likes ..."), or a leading capitalised name.
    Returns (None, None) when the row names nobody."""
    text = (row.get("text") or "").strip()
    person = (row.get("person") or "").strip()
    m = _QUALIFIED_SUBJECT_RE.match(text)
    if m:
        return m.group(1).strip(), _norm(m.group(2))
    # The relation the row carries in a field: "Sam likes:
    # fishing" with person_relation "brother" is the brother
    # Sam's fact, not any Sam's. Without it the fact attaches
    # to the one identity for the name, or to nobody when
    # there are two — never to the right one.
    rel = _norm(row.get("person_relation"))
    if person and rel and rel in RELATION_WORDS:
        return _first(person), rel
    if person:
        return _first(person), None
    m = _LEADING_NAME_RE.match(text)
    if m:
        return m.group(1).strip(), None
    return None, None


def _row_status(row):
    return (row.get("status") or "live").strip().lower()


def _edge_status_for_row(row):
    """A row's edges carry the row's own standing: live rows
    make live edges, superseded rows make expired edges (the
    no-fade rule — kept and marked, never deleted), hidden
    rows make hidden edges (forgotten, never surfaced)."""
    status = _row_status(row)
    if status == "superseded":
        return "expired"
    if status == "hidden":
        return "hidden"
    return "live"


def _situation_for_row(row, known_firsts):
    """Place + companions + date as fields, not just text.
    Place comes from an "at <place>" phrase; companions are
    other known people named in the row; date is the row's own
    date. Returns {} when nothing is captured — a row with no
    place and no companions has no situation, and none is
    invented for it."""
    text = (row.get("text") or "").strip()
    situation = {}
    m = _AT_PLACE_RE.search(text)
    if m:
        place = " ".join(m.group(1).split()).strip(" .")
        if place:
            situation["place"] = place
    low = " %s " % _norm(text)
    companions = []
    subject_first = _first(_row_subject(row)[0] or "")
    for first in sorted(known_firsts):
        if first == subject_first:
            continue
        if (" %s " % first) in low and first not in companions:
            companions.append(first)
    if companions:
        situation["companions"] = companions
    date = (row.get("valid_from") or row.get("created") or "").strip()
    if date:
        situation["date"] = date
    if "place" in situation or "companions" in situation:
        return situation
    return {}


def build_graph(store, people=None):
    """The graph for a store dict (+ the people book when
    given). Two passes over the rows, in id order:

    Pass 1 — identities, from evidence only: introduction rows,
    relation rows, qualified subjects, and people-book records.
    Pass 2 — facts, attached in order: a bare-name fact belongs
    to the identity most recently introduced for that name
    (the conversation's own context), else to the one identity
    for that name when there is exactly one, else to nobody —
    an unattributed fact stays unattributed rather than being
    guessed onto the wrong person.

    Never raises: a bad row is skipped, and the graph that
    comes back is the graph of everything that could be built.
    """
    graph = new_graph()
    rows = []
    try:
        rows = sorted((r for r in (store or {}).get("rows", [])
                       if isinstance(r, dict)),
                      key=lambda r: r.get("id", 0))
    except Exception:
        rows = []
    for row in rows:
        graph["_rows_by_id"][row.get("id")] = row

    # Pass 1 — identities.
    for row in rows:
        text = (row.get("text") or "").strip()
        parsed = _parse_intro_row(text)
        if parsed is not None:
            _ensure_person(graph, parsed[0], parsed[1], parsed[2])
            continue
        parsed = _parse_relation_row(text)
        if parsed is not None:
            _ensure_person(graph, parsed[0], parsed[1], True)
            continue
        m = _QUALIFIED_SUBJECT_RE.match(text)
        if m:
            _ensure_person(graph, m.group(1).strip(),
                           _norm(m.group(2)), False)
    # A row that carries the relation in a field, not in its
    # text: "My brother Sam likes fishing" is shaped as "Sam
    # likes: fishing" with person_relation "brother" — the
    # text alone can never name the brother's identity, so
    # the field is the evidence. Without it the bare-name Sam
    # has no identity at all, and a bare "Sam" resolves to
    # the one identity that does exist (the work Sam) instead
    # of asking (Phase 2 live test, Nov 21).
    for row in rows:
        person = (row.get("person") or "").strip()
        rel = _norm(row.get("person_relation"))
        if person and rel and rel in RELATION_WORDS:
            _ensure_person(graph, person, rel, True)
    book = (people or {}).get("people", {}) \
        if isinstance(people, dict) else {}
    for record in book.values():
        if not isinstance(record, dict) or record.get("hidden"):
            continue
        for name, qualifier, is_rel in \
                _identity_from_book_record(record):
            _ensure_person(graph, name, qualifier, is_rel)

    # Pass 2 — facts, in order, with the conversation's own
    # context as the tie-breaker.
    known_firsts = {f for (f, _q) in graph["_person_by_key"]}
    # Place phrases (Nov 21, direction 4): every "at <place>"
    # phrase in any row, plus every works-at / lives-in place,
    # collected BEFORE the loop so a later row can link to a
    # place an earlier row introduced ("The old boathouse is
    # by the river" links to the place "Book club is Thursday
    # at the old boathouse" introduced). A phrase that is just
    # a known person's name ("at Iris's") is not a place.
    _places = {}
    for row in rows:
        text = (row.get("text") or "").strip()
        for m in (_AT_PLACE_RE.search(text),):
            if m:
                phrase = " ".join(m.group(1).split()).strip(" .")
                _places.setdefault(_norm(phrase), phrase)
        for rx in (_WORKS_AT_RE, _LIVES_IN_RE):
            m = rx.match(text)
            if m:
                phrase = " ".join(m.group(2).split())
                _places.setdefault(_norm(phrase), phrase)
    _place_ids = {}
    for normed, phrase in sorted(_places.items()):
        if len(normed) < 3:
            continue
        if not _looks_like_place(phrase):
            continue
        base = normed[:-2] if normed.endswith("'s") else normed
        if base in known_firsts:
            continue
        place_id = "place:%s" % normed
        _add_node(graph, place_id, "place", phrase, {})
        _place_ids[normed] = place_id
    current = {}
    for row in rows:
        rid = row.get("id")
        text = (row.get("text") or "").strip()
        status = _edge_status_for_row(row)
        valid_from = row.get("valid_from") or None
        valid_to = row.get("valid_to") or None
        fact_id = "row:%s" % rid
        situation = _situation_for_row(row, known_firsts)
        _add_node(graph, fact_id, "fact", text[:80],
                  {"row_id": rid, "kind": row.get("kind") or "",
                   "status": _row_status(row),
                   "valid_from": valid_from, "valid_to": valid_to,
                   "situation": situation})
        # An intro or relation row re-points the context for
        # its name, and IS a fact about that person — the row
        # itself is the evidence the identity exists, so it
        # attaches to the identity it introduces. (A leading
        # "This" is not a name: _row_subject would read "This"
        # as the subject, which is why intros resolve here,
        # before the generic subject rule below.)
        parsed = _parse_intro_row(text)
        if parsed is not None:
            current[_first(parsed[0])] = (parsed[0], parsed[1])
            person_id = _person_node_id(_first(parsed[0]),
                                        parsed[1])
        else:
            parsed = _parse_relation_row(text)
            if parsed is not None:
                current[_first(parsed[0])] = (parsed[0], parsed[1])
                person_id = _person_node_id(_first(parsed[0]),
                                            parsed[1])
            else:
                person_id = None
                m = _QUALIFIED_SUBJECT_RE.match(text)
                if m:
                    current[_first(m.group(1))] = (
                        m.group(1).strip(), _norm(m.group(2)))
        if person_id is None:
            subject, qualifier = _row_subject(row)
            if subject:
                first = _first(subject)
                if qualifier:
                    cand = _person_node_id(first, qualifier)
                    if cand in graph["_person_by_key"].values():
                        person_id = cand
                if person_id is None:
                    if first in current:
                        name, qual = current[first]
                        person_id = _person_node_id(first, qual)
                    else:
                        idents = _identities_for_first(graph, first)
                        if len(idents) == 1:
                            person_id = idents[0][0]
        # The places this row itself establishes are remembered
        # (own_places): the at_place loop below skips them, so
        # a works-at row is not boosted twice — the
        # person→place link already says it.
        own_places = set()
        if person_id is not None:
            _add_edge(graph, "about", person_id, fact_id,
                      status=status, valid_from=valid_from,
                      valid_to=valid_to, evidence_row=rid)
            # Works-at / lives-in rows also get a person–place
            # edge, so "where does Sam work?" is a graph walk.
            m = _WORKS_AT_RE.match(text)
            if m:
                place = " ".join(m.group(2).split())
                place_id = "place:%s" % _norm(place)
                _add_node(graph, place_id, "place", place, {})
                _add_edge(graph, "works_at", person_id, place_id,
                          status=status, valid_from=valid_from,
                          valid_to=valid_to, evidence_row=rid)
                own_places.add(place_id)
            m = _LIVES_IN_RE.match(text)
            if m:
                place = " ".join(m.group(2).split())
                place_id = "place:%s" % _norm(place)
                _add_node(graph, place_id, "place", place, {})
                _add_edge(graph, "lives_in", person_id, place_id,
                          status=status, valid_from=valid_from,
                          valid_to=valid_to, evidence_row=rid)
                own_places.add(place_id)
        # Person–person edges: a row naming two known people
        # is evidence they were together, or at least mentioned
        # together. One name alone makes no edge.
        named = [f for f in known_firsts
                 if (" %s " % f) in (" %s " % _norm(text))]
        if len(named) >= 2:
            pair_ids = []
            for first in sorted(named):
                idents = _identities_for_first(graph, first)
                if len(idents) == 1:
                    pair_ids.append(idents[0][0])
            for i in range(len(pair_ids)):
                for j in range(i + 1, len(pair_ids)):
                    _add_edge(graph, "mentioned_with", pair_ids[i],
                              pair_ids[j], status=status,
                              valid_from=valid_from,
                              valid_to=valid_to, evidence_row=rid)
        # Fact–person "mentions" edges (Nov 21, direction 4):
        # a row naming a known person who is NOT its subject
        # still links to them — "Book club is Thursday at
        # Iris's." mentions Iris, and the walk from that fact
        # must reach Iris's other facts (multi-hop). The
        # subject's own link is the "about" edge above, so it
        # is skipped here; a first name shared by two people
        # links to nobody (guessing would be worse than
        # silence). The naming check here is possessive-aware
        # ("Iris's" names Iris) — the mentioned_with check
        # above is left exactly as it was. These edges never
        # enter _facts_by_person (index_graph only counts
        # about / works_at / lives_in), so person scoping and
        # fact_rows_for are unchanged — only the walk sees them.
        _tokens = {t[:-2] if t.endswith("'s") else t
                   for t in re.findall(r"[a-z][a-z\-']+",
                                       _norm(text))}
        for first in sorted(known_firsts):
            if first not in _tokens:
                continue
            idents = _identities_for_first(graph, first)
            if len(idents) != 1:
                continue
            pid = idents[0][0]
            if pid == person_id:
                continue
            _add_edge(graph, "mentions", fact_id, pid,
                      status=status, valid_from=valid_from,
                      valid_to=valid_to, evidence_row=rid)
        # Fact–place "at_place" edges (Nov 21, direction 4):
        # a row whose text contains a place phrase another row
        # introduced links to that place — "The old boathouse
        # is by the river" links to the place "Book club is
        # Thursday at the old boathouse" introduced. This is a
        # fact→place edge, distinct from the person→place
        # works-at / lives-in edge above (a works-at row gets
        # both: the person works there, and the fact is about
        # there). Place nodes are the pre-pass above; this only
        # links, never creates.
        low_text = _norm(text)
        for normed, place_id in sorted(_place_ids.items()):
            # Whole-phrase match, not substring: "all" must not
            # link a row that merely contains "small", "wall"
            # or "called" (see _looks_like_place). \b handles
            # a phrase at the end of a row ("...at the old
            # boathouse." still matches "old boathouse").
            if not re.search(r"\b%s\b" % re.escape(normed),
                             low_text):
                continue
            if place_id in own_places:
                continue
            _add_edge(graph, "at_place", fact_id, place_id,
                      status=status, valid_from=valid_from,
                      valid_to=valid_to, evidence_row=rid)
        # Fact–fact supersedes: the new row supersedes the old
        # one (edge new -> old), and the old row's edges are
        # already expired above. The supersession itself is
        # current. Only the replaced row records the link — its
        # superseded_by points AT the replacing row, so the
        # edge runs from the replacer to this row. The edge is
        # written once, in the right direction.
        superseded_by = row.get("superseded_by")
        if superseded_by is not None:
            _add_edge(graph, "supersedes",
                      "row:%s" % superseded_by, fact_id,
                      status="live", evidence_row=rid)
    index_graph(graph)
    return graph


def person_node(graph, first, qualifier=""):
    """The person node for one identity, or None."""
    node_id = graph.get("_person_by_key", {}).get(
        (_norm(first), _norm(qualifier)))
    if node_id is None:
        return None
    for node in graph.get("nodes", []):
        if node["id"] == node_id:
            return node
    return None


def people_with_relation(graph, relation):
    """Person nodes carrying this relation, in node order.
    "Who is my brother?" is this lookup."""
    relation = _norm(relation)
    out = []
    for node in graph.get("nodes", []):
        if node.get("kind") != "person":
            continue
        if _norm((node.get("attrs") or {}).get("relation")) == relation:
            out.append(node)
    return out


def fact_rows_for(graph, identity_node, polarity=None):
    """Live fact rows attached to one person, in row order.
    polarity="like" keeps only like rows (polarity like, or
    a "Sam likes: ..." shaped row). Superseded and hidden
    rows never come back here — what is true now is live."""
    node_id = (identity_node or {}).get("id")
    if node_id is None:
        return []
    rows = []
    for rid in graph.get("_facts_by_person", {}).get(node_id, []):
        row = graph.get("_rows_by_id", {}).get(rid)
        if row is None or _row_status(row) != "live":
            continue
        if polarity == "like":
            text = (row.get("text") or "")
            first = _first((identity_node.get("attrs") or {}).get("name"))
            like_match = _LIKE_ROW_RE.match(text)
            if row.get("polarity") == "like":
                rows.append(row)
            elif first and like_match and \
                    _norm(like_match.group(1)) == first:
                rows.append(row)
        else:
            rows.append(row)
    return rows


def work_rows_for(graph, identity_node):
    """Live "X works at Y" rows attached to one person, in row
    order."""
    node_id = (identity_node or {}).get("id")
    if node_id is None:
        return []
    rows = []
    for rid in graph.get("_facts_by_person", {}).get(node_id, []):
        row = graph.get("_rows_by_id", {}).get(rid)
        if row is None or _row_status(row) != "live":
            continue
        if _WORKS_AT_RE.match((row.get("text") or "").strip()):
            rows.append(row)
    return rows


def _split_mention(mention):
    """(name, qualifier, relation) from a mention in a
    question: "Sam from work" -> ("Sam", "work", None);
    "my brother Sam" -> ("Sam", None, "brother"); "Sam" ->
    ("Sam", None, None)."""
    words = (mention or "").strip().split()
    relation = None
    if len(words) >= 2 and words[0].lower() == "my":
        tail = _norm(" ".join(words[1:]))
        for rel in RELATION_WORDS:
            if tail == rel or tail.startswith(rel + " "):
                relation = rel
                words = words[1 + len(rel.split()):]
                break
        else:
            words = words[1:]
    text = " ".join(words)
    m = re.match(r"^([A-Z][\w\-']*) from ([a-z]+)$", text.strip(),
                 re.I)
    if m:
        return m.group(1).strip(), _norm(m.group(2)), relation
    m = re.match(r"^([a-z]+(?: [a-z]+)?) ([A-Z][\w\-']*)$",
                 text.strip())
    if m and _norm(m.group(1)) in RELATION_WORDS:
        return m.group(2).strip(), None, _norm(m.group(1))
    name = text.strip()
    if relation is not None:
        # "my brother Sam" left "Sam" after the strip above;
        # "brother Sam" without "my" is handled by the
        # relation-word match; a bare relation word left over
        # is not a name.
        pass
    return name, None, relation


def resolve_mention(mention, graph):
    """Resolve a name in a question to one person identity.

    Returns {"status": "resolved", "identity": node} on an
    exact match (full label, or a relation that names exactly
    one person), {"status": "ambiguous", "candidates": [nodes]}
    when the bare name covers two or more identities, and
    {"status": "unknown", "candidates": []} when nothing
    matches. Ambiguous is a real answer, not a failure: the
    caller asks, it never guesses."""
    name, qualifier, relation = _split_mention(mention)
    first = _first(name)
    if not first:
        return {"status": "unknown", "candidates": []}
    idents = _identities_for_first(graph, first)
    if not idents:
        return {"status": "unknown", "candidates": []}
    nodes = {}
    for node in graph.get("nodes", []):
        if node.get("kind") == "person":
            nodes[node["id"]] = node
    if qualifier:
        for node_id, qual in idents:
            if qual == qualifier:
                return {"status": "resolved",
                        "identity": nodes.get(node_id)}
        return {"status": "unknown", "candidates": []}
    if relation:
        matches = [nodes[nid] for nid, _q in idents
                   if _norm((nodes[nid].get("attrs") or {})
                            .get("relation")) == relation]
        if len(matches) == 1:
            return {"status": "resolved", "identity": matches[0]}
        if len(matches) > 1:
            return {"status": "ambiguous", "candidates": matches}
        return {"status": "unknown", "candidates": []}
    if len(idents) == 1:
        return {"status": "resolved", "identity": nodes.get(idents[0][0])}
    return {"status": "ambiguous",
            "candidates": [nodes[nid] for nid, _q in idents
                           if nid in nodes]}


def ask_question(resolution):
    """The ask for an ambiguous resolution: "I don't know
    which Sam you mean — your brother, or Sam from work?"
    It says it does not know AND asks — never a silent pick.
    Returns None when the resolution is not ambiguous."""
    if (resolution or {}).get("status") != "ambiguous":
        return None
    candidates = resolution.get("candidates") or []
    if len(candidates) < 2:
        return None
    parts = []
    for node in candidates:
        attrs = node.get("attrs") or {}
        name = attrs.get("name") or node.get("label", "")
        qualifier = attrs.get("qualifier") or ""
        if qualifier in RELATION_WORDS:
            parts.append("your %s" % qualifier)
        elif qualifier:
            parts.append("%s from %s" % (name, qualifier))
        else:
            parts.append(name)
    first = (candidates[0].get("attrs") or {}).get("first", "")
    name = (candidates[0].get("attrs") or {}).get("name") or first
    return ("I don't know which %s you mean — %s?"
            % (name, ", or ".join(parts)))


def _mention_from_question(query):
    """The person-shaped part of a question: "What does Sam
    from work like?" -> "Sam from work". Question words and
    the trailing verb go; the name phrase stays."""
    text = (query or "").strip()
    mention = re.sub(
        r"^(what does|what did|where does|where is|who is|"
        r"what's|what is|when does|when is)\s+", "", text, flags=re.I)
    mention = re.sub(r"\s+(like|love|do|work|live|lives)\s*\??\s*$",
                     "", mention, flags=re.I)
    return mention.strip(" ?")


def scope_candidates(graph, query, candidates):
    """The person scope for a retrieval pool: when the query
    names one person unambiguously while another person shares
    the first name, rows attached to the OTHER person leave
    the pool before fusion — a wrong Sam's facts must not
    reach the top 5 by outranking, they must not be candidates
    at all. Returns the scoped list, or None when no scoping
    applies (ambiguous, unknown, or no same-name rival)."""
    if not candidates:
        return None
    res = resolve_mention(_mention_from_question(query), graph)
    if res.get("status") != "resolved":
        return None
    identity = res.get("identity") or {}
    first = _norm((identity.get("attrs") or {}).get("first"))
    rivals = [nid for nid, _q in _identities_for_first(graph, first)
              if nid != identity.get("id")]
    if not rivals:
        return None
    rival_rows = set()
    for nid in rivals:
        rival_rows.update(graph.get("_facts_by_person", {}).get(nid, []))
    if not rival_rows:
        return None
    scoped = [r for r in candidates if r.get("id") not in rival_rows]
    return scoped


def pagerank_scores(graph, seeds, damping=PAGERANK_DAMPING,
                    iterations=PAGERANK_ITERATIONS):
    """Personalized PageRank over live edges only (undirected
    for spread: a fact spreads to its person and back).
    The teleport vector is uniform over the seed nodes. Fully
    deterministic — nodes iterate in id order, no randomness,
    no model."""
    nodes = sorted(n["id"] for n in graph.get("nodes", []))
    if not nodes or not seeds:
        return {}
    seed_set = [s for s in seeds if s in nodes]
    if not seed_set:
        return {}
    neighbours = {nid: set() for nid in nodes}
    for edge in graph.get("edges", []):
        if edge.get("status") != "live":
            continue
        a, b = edge.get("from"), edge.get("to")
        if a in neighbours and b in neighbours and a != b:
            neighbours[a].add(b)
            neighbours[b].add(a)
    n = len(nodes)
    teleport = {nid: (1.0 / len(seed_set) if nid in seed_set else 0.0)
                for nid in nodes}
    scores = dict(teleport)
    for _ in range(iterations):
        nxt = {}
        for nid in nodes:
            total = 0.0
            for other in neighbours[nid]:
                deg = len(neighbours[other])
                if deg:
                    total += scores[other] / deg
            nxt[nid] = (1.0 - damping) * teleport[nid] + damping * total
        scores = nxt
    return scores


def graph_ranking(graph, query, top_n=20):
    """The graph's ranking of rows for a question: Personalized
    PageRank seeded on the person the question names. Fact
    nodes rank by their own score. Returns [row_id, ...],
    best first. [] when the question names nobody the graph
    knows, or names two people at once — an ambiguous seed is
    no seed at all."""
    res = resolve_mention(_mention_from_question(query), graph)
    if res.get("status") != "resolved":
        return []
    seeds = [res["identity"]["id"]]
    scores = pagerank_scores(graph, seeds)
    if not scores:
        return []
    ranked = []
    for node in graph.get("nodes", []):
        if node.get("kind") != "fact":
            continue
        rid = (node.get("attrs") or {}).get("row_id")
        if rid is None:
            continue
        score = scores.get(node["id"], 0.0)
        if score > 0:
            ranked.append((rid, score))
    ranked.sort(key=lambda kv: (-kv[1], kv[0]))
    return [rid for rid, _s in ranked[:top_n]]


_TOPIC_STOP = frozenset(
    "what where when which who whom whose does did is are was were "
    "the a an of in on at to for and or how do you i my me your we "
    "they them there here this that it its is was".split())


def _topic_words(query):
    """Content words of a question: lowercase words of three
    letters or more, minus question words and stop words."""
    words = re.findall(r"[a-z][a-z\-']+", _norm(query))
    return [w for w in words if len(w) >= 3 and w not in _TOPIC_STOP]


def graph_ranking_topic(graph, query, top_n=20, seed_top_n=5):
    """The graph's ranking for a question that names nobody:
    Personalized PageRank seeded on the facts the question's
    own words match — the multi-hop leg (Nov 21, direction
    4). The walk spreads from a matching fact to its person
    or place and back to that person or place's other facts,
    so a second-hop fact with no word in common with the
    question can still rank ("Where is book club?" seeds on
    "Book club is Thursday at Iris's.", walks Iris, and
    reaches "Iris lives in the flat above the corner shop").
    Returns [row_id, ...], best first — SECOND-HOP facts
    only. The seed facts themselves are the keyword leg's
    job, so they are not repeated here: repeating them would
    double-count them in the fusion and drown out distinct
    rows (a question matching five near-duplicate rows would
    rank those five twice and never let a distinct row
    through). [] when no fact shares a content word with the
    question, or when the walk reaches nothing new.
    Deterministic, no model — the seeds are the
    best-matching facts by shared-word count."""
    words = _topic_words(query)
    if not words:
        return []
    rows_by_id = graph.get("_rows_by_id") or {}
    word_set = set(words)
    seeds = []
    for node in graph.get("nodes", []):
        if node.get("kind") != "fact":
            continue
        rid = (node.get("attrs") or {}).get("row_id")
        row = rows_by_id.get(rid)
        if row is None or _row_status(row) != "live":
            continue
        text_words = set(re.findall(
            r"[a-z][a-z\-']+", _norm(row.get("text") or "")))
        shared = len(word_set & text_words)
        if shared:
            seeds.append((node["id"], rid, shared))
    if not seeds:
        return []
    seeds.sort(key=lambda s: (-s[2], s[1]))
    seed_ids = [s[0] for s in seeds[:seed_top_n]]
    seed_set = set(seed_ids)
    scores = pagerank_scores(graph, seed_ids)
    if not scores:
        return []
    ranked = []
    for node in graph.get("nodes", []):
        if node.get("kind") != "fact":
            continue
        if node["id"] in seed_set:
            continue
        rid = (node.get("attrs") or {}).get("row_id")
        if rid is None:
            continue
        score = scores.get(node["id"], 0.0)
        if score > 0:
            ranked.append((rid, score))
    ranked.sort(key=lambda kv: (-kv[1], kv[0]))
    return [rid for rid, _s in ranked[:top_n]]


def edges_at(graph, date):
    """Edges valid on a date ("YYYY-MM-DD"): valid_from <= date
    and (no valid_to, or date <= valid_to). This is the
    "what was true then" view — an expired edge is still an
    edge, it just stops being true after its valid_to."""
    date = (date or "").strip()
    out = []
    for edge in graph.get("edges", []):
        start = edge.get("valid_from") or ""
        end = edge.get("valid_to") or ""
        if start and date and date < start:
            continue
        if end and date and date > end:
            continue
        out.append(edge)
    return out


def dated_recall(graph, store, day):
    """Date-aware recall through the graph (Stage 3 S3-8,
    memory-time graph half). The date half is S3-2's
    (dated memories become reminders); this is the recall
    leg that knows WHICH PERSON and WHICH TIME a dated row
    belongs to.

    For each dated live row on ``day`` (``forever_memory.
    dated_memories`` — the same rows the reminder system
    fires), resolve the person the row is about through the
    graph: the whole row text first, then — because a dated
    row is a sentence, not a name — each word of it in turn,
    so "Call Sam about the trip" finds Sam. The first
    resolved person wins; an ambiguous or unknown name
    resolves to nobody, and the row is still returned.
    A row about nobody gets person None — it is still a
    reminder, it just belongs to no person page. A person
    whose edges expired before the day shows valid_edges 0,
    and the row is still returned: an expired edge is still
    history, it just stops being true then.

    Uses the graph's per-person pages and validity windows —
    it does NOT rebuild them. Returns a list of {"row_id",
    "text", "date", "person", "person_node", "valid_edges"}.
    Never raises."""
    out = []
    try:
        from tools import forever_memory as fm
        rows = fm.dated_memories(store, day)
    except Exception:
        return out
    try:
        valid = edges_at(graph, day)
    except Exception:
        valid = []
    for row in rows:
        try:
            person = None
            node_id = None
            valid_edges = 0
            try:
                node = None
                text = row.get("text") or ""
                # The whole row first, then each word in turn
                # — a dated row is a sentence, not a name.
                attempts = [text] + [
                    w.strip(".,:;!?()[]\"'") for w in text.split()]
                for attempt in attempts:
                    if not attempt:
                        continue
                    try:
                        resolution = resolve_mention(attempt, graph)
                    except Exception:
                        continue
                    if (resolution or {}).get("status") == "resolved":
                        candidate = resolution.get("identity")
                        if candidate is not None:
                            node = candidate
                            break
                if node is not None:
                    node_id = node.get("id")
                    person = (node.get("attrs") or {}).get("name") \
                        or node.get("label")
            except Exception:
                node_id = None
            if node_id is not None:
                valid_edges = len(
                    [e for e in valid
                     if e.get("from") == node_id
                     or e.get("to") == node_id])
            out.append({"row_id": row.get("id"),
                        "text": row.get("text") or "",
                        "date": str(day)[:10],
                        "person": person,
                        "person_node": node_id,
                        "valid_edges": valid_edges})
        except Exception:
            continue
    return out


def person_importance(graph, identity_node):
    """One person's importance, from deterministic signals
    only: the best importance among their live facts, plus a
    little for how much is filed about them. 0–100, capped."""
    if identity_node is None:
        return 0
    rows = fact_rows_for(graph, identity_node)
    if not rows:
        return 0
    best = max(int(r.get("importance") or 0) for r in rows)
    bonus = min(20, 2 * len(rows))
    return min(100, best + bonus)


def person_page(graph, mention):
    """A per-person page, built from the graph — a view, not a
    new store. Every fact line cites the row it came from.
    Returns None when the mention names nobody, or names two
    people at once (ask first, page later)."""
    res = resolve_mention(mention, graph)
    if res.get("status") != "resolved":
        return None
    node = res["identity"]
    attrs = node.get("attrs") or {}
    name = attrs.get("name") or node.get("label", "")
    rows = fact_rows_for(graph, node)
    likes, does, places, events = [], [], [], []
    row_ids = []
    fact_nodes = {n["id"]: n for n in graph.get("nodes", [])
                  if n.get("kind") == "fact"}
    for row in rows:
        row_ids.append(row.get("id"))
        text = (row.get("text") or "").strip()
        is_event_row = False
        if row.get("polarity") == "like" or _LIKE_ROW_RE.match(text):
            likes.append(row)
        elif _WORKS_AT_RE.match(text) or _LIVES_IN_RE.match(text):
            places.append(row)
        elif _parse_intro_row(text) or _parse_relation_row(text):
            continue
        else:
            does.append(row)
            is_event_row = True
        # A situation belongs on the page only for a row that
        # is not already listed as a like or a place — a work
        # row's "at the bakery" is its place, not an event.
        if not is_event_row:
            continue
        fnode = fact_nodes.get("row:%s" % row.get("id"))
        situation = (fnode.get("attrs") or {}).get("situation") or {}
        if situation and (situation.get("place")
                          or situation.get("companions")):
            events.append((row, situation))
    connected = []
    for edge in graph.get("edges", []):
        if edge.get("kind") not in ("mentioned_with",
                                     "attended_with"):
            continue
        if edge.get("status") != "live":
            continue
        other = None
        if edge.get("from") == node["id"]:
            other = edge.get("to")
        elif edge.get("to") == node["id"]:
            other = edge.get("from")
        if other:
            for n in graph.get("nodes", []):
                if n["id"] == other and n.get("kind") == "person":
                    if n["label"] not in connected:
                        connected.append(n["label"])
    lines = [node.get("label", name)]
    for row in likes:
        lines.append("Likes %s. [row %s]"
                     % ((row.get("topic") or row.get("text") or "")
                        .strip(), row.get("id")))
    for row in places:
        lines.append("%s [row %s]"
                     % ((row.get("text") or "").strip().rstrip("."),
                        row.get("id")))
    for row in does:
        lines.append("%s [row %s]"
                     % ((row.get("text") or "").strip().rstrip("."),
                        row.get("id")))
    for row, situation in events:
        bits = []
        if situation.get("place"):
            bits.append("at %s" % situation["place"])
        if situation.get("companions"):
            bits.append("with %s" % ", ".join(situation["companions"]))
        if situation.get("date"):
            bits.append(situation["date"])
        lines.append("%s (%s) [row %s]"
                     % ((row.get("text") or "").strip().rstrip("."),
                        "; ".join(bits), row.get("id")))
    return {"name": name, "label": node.get("label", ""),
            "relation": attrs.get("relation"),
            "importance": person_importance(graph, node),
            "likes": [r.get("text") for r in likes],
            "places": [r.get("text") for r in places],
            "facts": [r.get("text") for r in does],
            "events": [{"text": r.get("text"), "situation": s}
                       for r, s in events],
            "connected_people": connected,
            "row_ids": row_ids, "lines": lines}


def render_person_page(page):
    """A person page as plain text, or "" when there is none."""
    if not page:
        return ""
    return "\n".join(page.get("lines", []))


def verify_person_page(page, store):
    """A person page verified like a daily summary: every cited
    row must exist in the store, and every fact line must trace
    to the row it cites. Returns (ok, problems). A page that
    fails verification is not shown — it is rebuilt, not
    patched."""
    problems = []
    if not page:
        return False, ["no page to verify"]
    rows = {}
    try:
        for row in (store or {}).get("rows", []):
            rows[row.get("id")] = row
    except Exception:
        rows = {}
    for rid in page.get("row_ids", []):
        if rid not in rows:
            problems.append("cited row %s is not in the store" % rid)
    for line in page.get("lines", []):
        m = re.search(r"\[row (\d+)\]", line)
        if not m:
            continue
        row = rows.get(int(m.group(1)))
        if row is None:
            problems.append("line cites missing row %s"
                            % m.group(1))
            continue
        claim = line[:m.start()].strip().rstrip(".")
        if claim and _norm(claim) not in _norm(row.get("text") or "") \
                and not any(_norm(w) in _norm(row.get("text") or "")
                            for w in claim.split() if len(w) > 3):
            problems.append("line %r does not trace to row %s"
                            % (line[:60], m.group(1)))
    return (not problems), problems


def synthesize_values(store, graph=None, top_n=5):
    """What the owner cares about, from deterministic signals
    only: repetition (how many live rows share a topic) and
    emphasis (their importance). Re-derived every time it is
    called — the weekly pass calls it, nothing stores it as
    truth. Time spent is NOT a signal: no time-spent record
    exists, so it is not used and not claimed. Returns
    [{"value", "count", "score", "evidence_rows"}]."""
    counts = Counter()
    importance = Counter()
    evidence = {}
    rows = []
    try:
        rows = [r for r in (store or {}).get("rows", [])
                if isinstance(r, dict)
                and (r.get("status") or "live") == "live"]
    except Exception:
        rows = []
    for row in rows:
        topics = []
        if row.get("polarity") == "like" and row.get("topic"):
            topics.append(_norm(row.get("topic")))
        topic = _norm(row.get("topic") or "")
        if topic and topic not in topics:
            topics.append(topic)
        for topic in topics:
            if not topic:
                continue
            counts[topic] += 1
            importance[topic] += int(row.get("importance") or 0)
            evidence.setdefault(topic, []).append(row.get("id"))
    scored = []
    for topic, count in counts.items():
        score = count + importance[topic] / 100.0
        scored.append({"value": topic, "count": count,
                       "score": round(score, 2),
                       "evidence_rows": evidence.get(topic, [])})
    scored.sort(key=lambda d: (-d["score"], d["value"]))
    return scored[:top_n]


def graph_status(store, people=None):
    """Plain facts about the graph for status/diagnostics.
    Never raises."""
    try:
        graph = build_graph(store, people)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    kinds = Counter(n.get("kind") for n in graph["nodes"])
    statuses = Counter(e.get("status") for e in graph["edges"])
    ambiguous = []
    firsts = Counter()
    for (first, _q) in graph["_person_by_key"]:
        firsts[first] += 1
    for first, count in sorted(firsts.items()):
        if count > 1:
            ambiguous.append(first)
    return {"ok": True,
            "people": kinds.get("person", 0),
            "facts": kinds.get("fact", 0),
            "places": kinds.get("place", 0),
            "edges": len(graph["edges"]),
            "live_edges": statuses.get("live", 0),
            "expired_edges": statuses.get("expired", 0),
            "hidden_edges": statuses.get("hidden", 0),
            "ambiguous_names": ambiguous}


def to_storage(graph):
    """The persistable shape: nodes + edges only. Indexes
    (keys starting with "_") are derived and never stored."""
    return {"nodes": graph.get("nodes", []),
            "edges": graph.get("edges", [])}


def from_storage(data, store=None):
    """A persisted nodes/edges dict back into a graph, with
    indexes rebuilt. ``store`` (when given) supplies the row
    dicts for _rows_by_id, so fact lookups work on a loaded
    graph too. Never raises."""
    graph = new_graph()
    try:
        graph["nodes"] = list((data or {}).get("nodes", []))
        graph["edges"] = list((data or {}).get("edges", []))
    except Exception:
        graph = new_graph()
    try:
        for row in (store or {}).get("rows", []) or []:
            if isinstance(row, dict):
                graph["_rows_by_id"][row.get("id")] = row
    except Exception:
        pass
    index_graph(graph)
    return graph


__all__ = [
    "build_graph", "index_graph", "resolve_mention",
    "ask_question", "scope_candidates", "pagerank_scores",
    "graph_ranking", "edges_at", "people_with_relation",
    "fact_rows_for", "work_rows_for", "person_node",
    "person_importance", "person_page", "render_person_page",
    "verify_person_page", "synthesize_values", "graph_status",
    "to_storage", "from_storage", "RELATION_WORDS",
]
