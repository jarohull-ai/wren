"""The document graph (Stage 4 S3) — what do we know about X
across all my files?

The library exists; the graph is the thing that walks it.
On ingest, entities (people, companies, products, places,
dates, amounts) and their links are extracted into one plain
JSON graph file, `self/document_graph.json`, so the owner can
ask "what do we know about Supplier X across all my files?"
by walking links, not keyword. No graph-database server.
Every edge points at its source passage. Each fact carries
when it was true and when Wren learned it.

Rules that matter:

- The graph lives over document passages. The memory graph
  lives over memory rows (`tools/memory_graph.py`). The two
  are never merged, and no edge crosses from one to the other.
  Document facts never leak into memory — this module never
  imports the memory store at all, and never writes to it.
- A wrong edge is worse than no edge. Two live edges that say
  different things about the same entity and the same
  single-valued relation (based-in, costs, founded) are both
  contested, and the catch is logged — the wrong value never
  appears in an answer as a fact. A passage that says the
  thing CHANGED ("moved its office to Texas") supersedes the
  old edge instead: the old value keeps its validity window
  and the new one is live.
- Extraction runs at ingest only, and only when the
  `knowledge_graph` switch is ON — nothing is extracted until
  she turns the leg on, so the graph file does not grow behind
  her back. With the switch OFF, Ask-my-files answers exactly
  as it does today.
- The two-stage contradiction check (Stage 3 S3-8's shape):
  a loose similarity pre-filter, then one small yes/no call.
  Without a judge it defaults False — never contests on a
  guess. The deterministic attribute rule above is what
  catches the provable conflicts; the two-stage check is for
  the ones worded differently.
- Resolution follows the memory graph's patterns (exact, then
  context, then ask): an exact normalized match merges; the
  same text as a different kind stays a separate node and the
  answer says so; nothing is ever silently merged.
- Stdlib only. Never raises.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
DEFAULT_GRAPH_PATH = SELF_DIR / "document_graph.json"
GRAPH_VERSION = 1

# Single-valued relations: one live value per entity. A second
# live value with no change language is a conflict, not an
# update. Multi-valued relations (supplies, mentioned-with,
# is-a) can hold many targets and are never contested.
SINGLE_VALUED = ("based-in", "costs", "founded")

# Change language: this passage says the thing changed, so the
# old edge is superseded (its validity window closes) rather
# than contested.
CHANGE_WORDS = ("moved", "relocated", "now based", "changed to",
                "replaced", "moved its office",
                "moved its headquarters")

# The two-stage check's pre-filter floor (Stage 3 S3-8's
# number, same threshold, same meaning: below it the pair is
# not a contradiction candidate at all).
TWO_STAGE_PREFILTER = 0.35

_MONTHS = ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November",
           "December")
_MONTH_RE = "|".join(_MONTHS)

# Words that are capitalized only because they start a
# sentence, or are not names at all. A capitalized run
# containing one of these is not an entity.
_NAME_STOPWORDS = set(_MONTHS) | {
    "The", "A", "An", "I", "We", "It", "This", "That", "These",
    "Those", "In", "On", "At", "For", "With", "From", "To", "Of",
    "And", "Or", "But", "If", "When", "Monday", "Tuesday",
    "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November",
    "December", "Note", "Please", "Dear", "Hello", "Hi",
}

_COMPANY_SUFFIXES = ("Ltd", "Inc", "LLC", "Co", "Company",
                     "Supplies", "Trading", "Group", "Partners",
                     "Corp", "Corporation", "PLC", "GmbH")

_DATE_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_DATE_LONG = re.compile(
    r"\b(?:%s)\s+\d{1,2},\s+\d{4}\b|\b\d{1,2}\s+(?:%s)\s+\d{4}\b"
    % (_MONTH_RE, _MONTH_RE))
_AMOUNT = re.compile(
    r"[$\u00a3\u20ac]\s?[\d,]+(?:\.\d{2})?|"
    r"\b(?:USD|GBP|EUR)\s?[\d,]+(?:\.\d{2})?\b")
_CAP_WORD = r"[A-Z][\w\'-]*"
_CAP_RUN = re.compile(
    r"\b(%s(?:\s+%s){1,3})\b" % (_CAP_WORD, _CAP_WORD))
_CAP_SINGLE = re.compile(r"\b(%s)\b" % _CAP_WORD)

_BASED_IN = re.compile(
    r"\b(is based in|is located in|has its office in|"
    r"is headquartered in|is in)\b\s+"
    r"(%s(?:\s+%s){0,3})" % (_CAP_WORD, _CAP_WORD))
_SUPPLIES = re.compile(
    r"\b(supplies|sells|provides|delivers)\b\s+(?:the\s+)?"
    r"([A-Za-z][\w\'-]*(?:\s+[A-Za-z][\w\'-]*){0,3})")
_COSTS = re.compile(
    r"\b(costs|cost|is priced at|is)\b\s+"
    r"([$€£]\s?[\d,]+(?:\.\d{2})?|"
    r"(?:USD|GBP|EUR)\s?[\d,]+(?:\.\d{2})?)\b")
_FOUNDED = re.compile(
    r"\b(was founded|was started|opened|began)\b(?:\s+in)?\s+"
    r"(\d{4}-\d{2}-\d{2}|(?:%s)\s+\d{1,2},\s+\d{4}|"
    r"\d{1,2}\s+(?:%s)\s+\d{4}|\d{4})"
    % (_MONTH_RE, _MONTH_RE))
_MOVED = re.compile(
    r"\b(moved|relocated|moved its office|"
    r"moved its headquarters)\b[^.]{0,40}?\bto\b\s+"
    r"(%s(?:\s+%s){0,3})" % (_CAP_WORD, _CAP_WORD))
_IS_A = re.compile(
    r"\b(is|was)\s+a\s+([a-z][\w-]*(?:\s+[a-z][\w-]*){0,2})")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(value):
    """The merge key: lowercase, anything not a letter or
    digit becomes a dash, edges trimmed."""
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")


def _norm_amount(value):
    """An amount's merge key: the number only, no currency,
    no commas — $1,250.00 and USD 1250.00 are the same value."""
    digits = re.sub(r"[^0-9.]", "", value or "")
    if "." in digits:
        whole, frac = digits.split(".", 1)
        return "%s.%s" % (whole.lstrip("0") or "0",
                          (frac + "00")[:2])
    return (digits.lstrip("0") or "0") + ".00"


def knowledge_graph_enabled(switches_path=None):
    """True only when the knowledge_graph switch is on. A
    missing or unreadable switches file reads as off — the
    graph never runs on a guess. Same shape as the library's
    ask_my_files_enabled, read locally so this module never
    imports the library."""
    path = Path(switches_path) if switches_path else \
        SELF_DIR / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return bool(data.get("knowledge_graph", False))


def new_graph():
    return {"version": GRAPH_VERSION, "entities": {},
            "edges": [], "catches": []}


def _fresh_graph_after_corrupt(path):
    """A fresh graph for an unreadable file, with a note saying
    so — and the unreadable file moved aside first (never
    deleted), so the next ingest cannot overwrite it."""
    try:
        from tools import safe_io

        kept = safe_io.quarantine_corrupt(path)
        note = safe_io.corrupt_note(path, kept)
    except Exception:
        note = ("I could not read %s, so I am starting from an "
                "empty one." % path)
    print(note)
    graph = new_graph()
    graph["note"] = note
    return graph


def load_graph(path=None):
    """Load the graph file. A missing file is a fresh graph,
    never a crash. A corrupt or wrong-shaped file is a fresh
    graph too — and the load says so in the returned graph's
    note, so a wiped graph is visible, not silent — after the
    unreadable file has been moved aside, never deleted."""
    path = Path(path) if path else DEFAULT_GRAPH_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        if not path.exists():
            return new_graph()
        return _fresh_graph_after_corrupt(path)
    except ValueError:
        return _fresh_graph_after_corrupt(path)
    if not isinstance(data, dict) or not isinstance(
            data.get("entities"), dict) or not isinstance(
            data.get("edges"), list):
        return _fresh_graph_after_corrupt(path)
    data.setdefault("catches", [])
    return data


def save_graph(graph, path=None):
    """Atomic save (tmp file + rename). Never raises — a failed
    save returns False and the old file stays. A load-event
    ``note`` (see load_graph) is not graph data and is never
    written."""
    path = Path(path) if path else DEFAULT_GRAPH_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = graph
        if isinstance(graph, dict):
            data = {k: v for k, v in graph.items() if k != "note"}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _entity_id(kind, normalized):
    return "%s:%s" % (kind, normalized)


def _ensure_entity(graph, kind, label, source):
    """Merge on the exact normalized match (the memory
    graph's first resolution step). Returns the node id."""
    normalized = _norm_amount(label) if kind == "amount" \
        else _norm(label)
    node_id = _entity_id(kind, normalized)
    node = graph["entities"].get(node_id)
    if node is None:
        node = {"id": node_id, "kind": kind, "label": label,
                "normalized": normalized,
                "first_seen": _now(), "sources": []}
        graph["entities"][node_id] = node
    if source and source not in node["sources"]:
        node["sources"].append(source)
    return node_id


def _add_edge(graph, from_id, to_id, relation, quote, source,
              valid_from=None):
    edge = {"id": "e%d" % (len(graph["edges"]) + 1),
            "from": from_id, "to": to_id, "relation": relation,
            "quote": quote, "file": source.get("file", ""),
            "chunk": source.get("chunk", 0),
            "learned": _now(),
            "valid_from": valid_from or _now()[:10],
            "valid_to": None, "status": "live", "note": ""}
    graph["edges"].append(edge)
    return edge


def _sentences(text):
    return [s.strip() for s in
            re.split(r"(?<=[.!?])\s+|\n+", text or "")
            if s.strip()]


def _name_spans(sentence):
    """Capitalized runs that look like names, with their
    spans. A run containing a stopword is not a name, and a
    run at the very start of a sentence counts only when it
    has two or more words (a single capitalized word opening
    a sentence is usually just a capital)."""
    spans = []
    for m in _CAP_RUN.finditer(sentence):
        phrase = m.group(1)
        words = phrase.split()
        # A run that opens with a stopword ("The Acme
        # Supplies") is still a name once the stopword is
        # stripped — the stopword is the sentence, not the
        # name. A run that IS only stopwords is not a name.
        while words and words[0] in _NAME_STOPWORDS:
            words.pop(0)
        if not words:
            continue
        if any(w in _NAME_STOPWORDS for w in words):
            continue
        phrase = " ".join(words)
        # The kept tail starts where the stripped words ended.
        kept_start = m.group(1).find(phrase)
        spans.append((m.start() + kept_start,
                      m.start() + kept_start + len(phrase),
                      phrase))
    return spans


def _kind_for_name(phrase, sentence, verb_context):
    """Best-effort kind. A company suffix, or the subject of a
    business verb, is a company; the target of a supplies verb
    is a product; otherwise a two-word capitalized name is a
    person. The kind is always visible on the node, and the
    source passage is always attached, so a wrong kind is
    checkable, never hidden."""
    last = phrase.split()[-1].rstrip(".")
    if last in _COMPANY_SUFFIXES:
        return "company"
    if verb_context in ("supplies", "based-in", "costs", "founded"):
        return "company"
    if verb_context == "supplied":
        return "product"
    return "person"


def extract_entities(text):
    """Extract entities + relations from one passage. Returns
    (entities, relations): entities are {kind, label} dicts,
    relations are {subject, relation, target_kind,
    target_label, quote, change} dicts. Deterministic, stdlib
    only — a heuristic extractor, and it says so: every
    entity carries its source passage, so a wrong one is
    traceable to the words it came from. Names are capitalized
    runs; a lowercase product name ("steel bolts") is found
    as a supplies target, but it is not a relation subject —
    relations are only ever attributed to a named entity,
    never guessed from a bare noun phrase."""
    entities = []
    relations = []
    seen = set()

    def _add(kind, label):
        key = (kind, _norm_amount(label) if kind == "amount"
               else _norm(label))
        if key not in seen and label.strip():
            seen.add(key)
            entities.append({"kind": kind, "label": label.strip()})

    sentences = _sentences(text)
    for sentence in sentences:
        for m in _DATE_ISO.finditer(sentence):
            _add("date", m.group(0))
        for m in _DATE_LONG.finditer(sentence):
            _add("date", m.group(0))
        for m in _AMOUNT.finditer(sentence):
            _add("amount", m.group(0))
        names = _name_spans(sentence)
        # Single capitalized words that repeat in the whole
        # text are recurring names (a one-word company like
        # "Acme") — counted across the passage, not the
        # sentence, so a one-off capital is not an entity.
        words = [w for w in _CAP_SINGLE.findall(text)
                 if w not in _NAME_STOPWORDS and len(w) > 2]
        from collections import Counter
        repeated = {w for w, c in Counter(words).items() if c >= 2}
        for m in _CAP_SINGLE.finditer(sentence):
            word = m.group(1)
            if word in repeated and not any(
                    s <= m.start() < e for s, e, _ in names):
                names.append((m.start(), m.end(), word))
        names.sort()
        for _s, _e, phrase in names:
            _add("person", phrase)

        def _subject_before(pos):
            """The last name ending before this position — the
            subject of the verb that follows it."""
            before = [p for s, e, p in names if e <= pos]
            return before[-1] if before else None

        m = _BASED_IN.search(sentence)
        if m:
            subject = _subject_before(m.start())
            if subject:
                relations.append({
                    "subject": subject, "relation": "based-in",
                    "target_kind": "place",
                    "target_label": m.group(2).strip(),
                    "quote": sentence, "change": False})
        m = _MOVED.search(sentence)
        if m:
            subject = _subject_before(m.start())
            if subject:
                relations.append({
                    "subject": subject, "relation": "based-in",
                    "target_kind": "place",
                    "target_label": m.group(2).strip(),
                    "quote": sentence, "change": True})
        for m in _SUPPLIES.finditer(sentence):
            subject = _subject_before(m.start())
            if subject:
                relations.append({
                    "subject": subject, "relation": "supplies",
                    "target_kind": "product",
                    "target_label": m.group(2).strip(),
                    "quote": sentence, "change": False})
        m = _COSTS.search(sentence)
        if m:
            subject = _subject_before(m.start())
            if subject:
                relations.append({
                    "subject": subject, "relation": "costs",
                    "target_kind": "amount",
                    "target_label": m.group(2).strip(),
                    "quote": sentence, "change": False})
        m = _FOUNDED.search(sentence)
        if m:
            subject = _subject_before(m.start())
            if subject:
                relations.append({
                    "subject": subject, "relation": "founded",
                    "target_kind": "date",
                    "target_label": m.group(2).strip(),
                    "quote": sentence, "change": False})
        m = _IS_A.search(sentence)
        if m:
            subject = _subject_before(m.start())
            if subject:
                relations.append({
                    "subject": subject, "relation": "is-a",
                    "target_kind": "role",
                    "target_label": m.group(2).strip(),
                    "quote": sentence, "change": False})
    # Fix the kinds now the relations are known: a name that
    # is the subject of a business relation is a company, the
    # target of a supplies verb is a product.
    business_subjects = {r["subject"] for r in relations
                         if r["relation"] in (
                             "based-in", "costs", "founded",
                             "supplies")}
    for ent in entities:
        if ent["kind"] == "person" and (
                ent["label"] in business_subjects
                or ent["label"].split()[-1].rstrip(".")
                in _COMPANY_SUFFIXES):
            ent["kind"] = "company"
    return entities, relations


def _jaccard(text_a, text_b):
    """Token Jaccard — the cheap Stage-1 measure, same as the
    memory graph's two-stage check without an embedder."""
    def _tokens(t):
        return set(re.findall(r"[a-z0-9]+", (t or "").lower()))
    a, b = _tokens(text_a), _tokens(text_b)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def two_stage_passage_check(passage_a, passage_b, judge=None):
    """Stage 3 S3-8's shape, for two passages about the same
    entity. Stage 1: token Jaccard must reach the floor, or
    the pair is not a candidate at all and no judge call is
    ever spent. Stage 2: one small yes/no call — True means
    the passages contradict each other. Without a judge it
    defaults False: never contests on a guess. Returns
    {"contradicts", "stage", "similarity", "reason"}."""
    try:
        sim = _jaccard(passage_a, passage_b)
        if sim < TWO_STAGE_PREFILTER:
            return {"contradicts": False, "stage": "prefilter",
                    "similarity": round(sim, 3),
                    "reason": "The passages are too different "
                              "to be about the same claim."}
        if judge is None:
            return {"contradicts": False, "stage": "judge",
                    "similarity": round(sim, 3),
                    "reason": "No judge was given, so nothing "
                              "is confirmed."}
        try:
            verdict = bool(judge(passage_a, passage_b))
        except Exception:
            return {"contradicts": False, "stage": "judge",
                    "similarity": round(sim, 3),
                    "reason": "The judge call failed, so "
                              "nothing is confirmed."}
        return {"contradicts": verdict, "stage": "judge",
                "similarity": round(sim, 3),
                "reason": ("The judge said the passages "
                           "contradict each other."
                           if verdict else
                           "The judge said the passages agree.")}
    except Exception:
        return {"contradicts": False, "stage": "prefilter",
                "similarity": 0.0,
                "reason": "The check could not run."}


def _live_conflict(graph, from_id, relation, to_id):
    """A live edge with the same subject + single-valued
    relation but a different target — the provable conflict.
    Returns the old edge, or None."""
    if relation not in SINGLE_VALUED:
        return None
    for edge in graph["edges"]:
        if (edge["from"] == from_id
                and edge["relation"] == relation
                and edge["status"] == "live"
                and edge["to"] != to_id):
            return edge
    return None


def ingest_document(graph_path, file_path, chunks, date=None,
                    judge=None):
    """Extract a file's passages into the graph. ``chunks``
    are dicts with "text" (and "page"/"section" when known)
    or plain strings. Returns a report dict, never raises.
    The switch is the caller's job — this function extracts
    what it is given; the ingest hook checks the switch."""
    report = {"file": str(file_path), "entities_added": 0,
              "edges_added": 0, "contested": 0, "superseded": 0,
              "catches": [], "status": ""}
    try:
        graph = load_graph(graph_path)
        before_entities = len(graph["entities"])
        before_edges = len(graph["edges"])
        day = date or _now()[:10]
        for index, chunk in enumerate(chunks or []):
            if isinstance(chunk, dict):
                text = chunk.get("text") or ""
                page = chunk.get("page")
                section = chunk.get("section") or ""
            else:
                text = str(chunk)
                page = None
                section = ""
            if not text.strip():
                continue
            source = {"file": str(file_path), "chunk": index,
                      "page": page, "section": section}
            entities, relations = extract_entities(text)
            # The passage itself is the citation: keep the
            # first line, trimmed, as the quote source.
            quote_source = text.strip().split("\n")[0][:400]
            for ent in entities:
                _ensure_entity(graph, ent["kind"], ent["label"],
                               source)
            for rel in relations:
                subject_kind = "company"
                for ent in entities:
                    if ent["label"] == rel["subject"]:
                        subject_kind = ent["kind"]
                        break
                from_id = _ensure_entity(
                    graph, subject_kind, rel["subject"], source)
                to_id = _ensure_entity(
                    graph, rel["target_kind"],
                    rel["target_label"], source)
                quote = rel["quote"]
                old = _live_conflict(graph, from_id,
                                     rel["relation"], to_id)
                if old is not None:
                    if rel["change"]:
                        # Change language: the old value was
                        # true until this passage's date.
                        old["status"] = "superseded"
                        old["valid_to"] = day
                        old["note"] = ("Superseded by %s: the "
                                       "passage says it changed."
                                       % source["file"])
                        report["superseded"] += 1
                    else:
                        # Plain restatement of a different
                        # value: both are contested, neither
                        # is believed, and the catch is
                        # logged with both files named.
                        old["status"] = "contested"
                        old["note"] = ("Contested: %s says "
                                       "otherwise."
                                       % source["file"])
                        catch = {
                            "date": _now(),
                            "entity": graph["entities"][from_id][
                                "label"],
                            "relation": rel["relation"],
                            "old_value": graph["entities"][
                                old["to"]]["label"],
                            "new_value": rel["target_label"],
                            "old_file": old["file"],
                            "new_file": source["file"],
                            "note": ("Two files disagree about "
                                     "%s %s — neither value is "
                                     "believed until the owner "
                                     "says which is right."
                                     % (graph["entities"][from_id][
                                         "label"],
                                        rel["relation"]))}
                        graph["catches"].append(catch)
                        report["catches"].append(catch)
                        report["contested"] += 1
                        edge = _add_edge(
                            graph, from_id, to_id,
                            rel["relation"], quote, source,
                            valid_from=day)
                        edge["status"] = "contested"
                        edge["note"] = ("Contested: %s says "
                                        "otherwise."
                                        % old["file"])
                        continue
                _add_edge(graph, from_id, to_id, rel["relation"],
                          quote, source, valid_from=day)
            # Co-occurrence: every pair of entities in the
            # same passage is mentioned together. Never
            # contested — it only says they appear together.
            ids = []
            for ent in entities:
                ids.append(_entity_id(
                    ent["kind"],
                    _norm_amount(ent["label"])
                    if ent["kind"] == "amount"
                    else _norm(ent["label"])))
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    if ids[i] == ids[j]:
                        continue
                    _add_edge(graph, ids[i], ids[j],
                              "mentioned-with", quote_source,
                              source, valid_from=day)
        report["entities_added"] = (len(graph["entities"])
                                    - before_entities)
        report["edges_added"] = (len(graph["edges"])
                                 - before_edges)
        report["status"] = ("Added %d entities and %d edges "
                            "from %s."
                            % (report["entities_added"],
                               report["edges_added"],
                               Path(file_path).name))
        if report["catches"]:
            report["status"] += (" %d conflict(s) caught and "
                                 "logged — neither value is "
                                 "believed." % len(report["catches"]))
        if not save_graph(graph, graph_path):
            report["status"] = ("The graph was built but could "
                                "not be saved.")
        return report
    except Exception as e:
        report["status"] = ("That file could not be added to "
                            "the graph (%s) — nothing was "
                            "changed." % e.__class__.__name__)
        return report


def pagerank_scores(graph, seeds, damping=0.85, rounds=20):
    """PageRank-as-a-list (the memory graph's pattern):
    rank the walk's nodes by how connected they are, so the
    most connected facts come first. Seeds are the start
    nodes, and the walk teleports back to them — a
    personalized PageRank — so the entity the walk started
    from stays at the top instead of washing out to the
    graph's average. Returns [(node_id, score)] sorted
    highest first."""
    try:
        nodes = list(graph.get("entities", {}).keys())
        if not nodes:
            return []
        out_links = {n: [] for n in nodes}
        for edge in graph.get("edges", []):
            if edge.get("status") != "live":
                continue
            if edge["from"] in out_links and edge["to"] in out_links:
                out_links[edge["from"]].append(edge["to"])
        seeds = [s for s in seeds if s in out_links] or nodes[:1]
        teleport = {n: (1.0 / len(seeds) if n in seeds else 0.0)
                    for n in nodes}
        scores = dict(teleport)
        for _ in range(rounds):
            new = {}
            for node in nodes:
                rank = (1.0 - damping) * teleport[node]
                for src, targets in out_links.items():
                    if node in targets:
                        rank += damping * scores[src] / len(targets)
                new[node] = rank
            scores = new
        return sorted(scores.items(), key=lambda kv: -kv[1])
    except Exception:
        return []


def _resolve_name(graph, name):
    """All nodes whose normalized label matches the name, any
    kind. Same text as a different kind stays separate, and
    the answer says so."""
    wanted = _norm(name)
    return [node for node in graph.get("entities", {}).values()
            if node.get("normalized") == wanted]


def walk_about(graph, name, depth=2):
    """Walk links from the named entity. Returns {"found",
    "nodes", "claims", "disagreement", "ranked"}: claims are
    live edges only, every one traced to its source passage;
    contested edges are never claims — they are the
    disagreement, named with their files, values unquoted."""
    out = {"found": False, "nodes": [], "claims": [],
           "disagreement": None, "ranked": []}
    try:
        nodes = _resolve_name(graph, name)
        if not nodes:
            return out
        out["found"] = True
        out["nodes"] = [{"id": n["id"], "kind": n["kind"],
                         "label": n["label"]} for n in nodes]
        seeds = [n["id"] for n in nodes]
        seen = set(seeds)
        frontier = list(seeds)
        reached = set(seeds)
        for _ in range(depth):
            nxt = []
            for edge in graph.get("edges", []):
                if edge.get("status") != "live":
                    continue
                if edge["from"] in frontier and \
                        edge["to"] not in seen:
                    seen.add(edge["to"])
                    reached.add(edge["to"])
                    nxt.append(edge["to"])
                if edge["to"] in frontier and \
                        edge["from"] not in seen:
                    seen.add(edge["from"])
                    reached.add(edge["from"])
                    nxt.append(edge["from"])
            frontier = nxt
            if not frontier:
                break
        for edge in graph.get("edges", []):
            if edge.get("status") != "live":
                continue
            if edge["from"] in reached or edge["to"] in reached:
                out["claims"].append({
                    "from": graph["entities"][edge["from"]]["label"],
                    "from_kind": graph["entities"][edge["from"]][
                        "kind"],
                    "from_id": edge["from"],
                    "relation": edge["relation"],
                    "to": graph["entities"][edge["to"]]["label"],
                    "to_kind": graph["entities"][edge["to"]]["kind"],
                    "to_id": edge["to"],
                    "quote": edge["quote"],
                    "file": edge["file"],
                    "chunk": edge["chunk"],
                    "valid_from": edge.get("valid_from", ""),
                    "valid_to": edge.get("valid_to") or "",
                })
        # Contested edges touching the walk: the disagreement,
        # with files named and values NOT quoted as facts.
        contested = [e for e in graph.get("edges", [])
                     if e.get("status") == "contested" and
                     (e["from"] in reached or e["to"] in reached)]
        if contested:
            edge = contested[0]
            out["disagreement"] = {
                "entity": graph["entities"][edge["from"]]["label"],
                "relation": edge["relation"],
                "files": sorted({e["file"] for e in contested}),
                "note": ("Two files disagree about %s %s — "
                         "neither value is believed until the "
                         "owner says which is right. See the "
                         "catch log for the detail."
                         % (graph["entities"][edge["from"]][
                             "label"], edge["relation"]))}
        out["ranked"] = pagerank_scores(graph, seeds)
        # Claims in ranked order: the most connected facts
        # first, then the rest in file order.
        rank_of = {node: -score for node, score
                   in out["ranked"]}
        out["claims"].sort(key=lambda c: (
            min(rank_of.get(c["from_id"], 0.0),
                rank_of.get(c["to_id"], 0.0)),
            c["file"]))
        return out
    except Exception:
        return out


def render_answer(walk, name):
    """Plain words for a walk: every claim with its passage,
    nothing without a source."""
    if not walk.get("found"):
        return ("I don't have %r in the document graph — "
                "nothing in your files mentions it by that name."
                % name)
    lines = ["What I know about %s across your files:"
             % walk["nodes"][0]["label"]]
    if len(walk["nodes"]) > 1:
        kinds = ", ".join("%s (%s)" % (n["label"], n["kind"])
                          for n in walk["nodes"])
        lines.append("That name matches more than one thing: %s."
                     % kinds)
    if not walk["claims"]:
        lines.append("Nothing linked yet — the name is in the "
                     "graph, but no claims about it are live.")
    for claim in walk["claims"]:
        lines.append("- %s %s %s (from %s: \"%s\")"
                     % (claim["from"], claim["relation"],
                        claim["to"], Path(claim["file"]).name,
                        claim["quote"]))
    if walk.get("disagreement"):
        lines.append("")
        lines.append("Disagreement: %s"
                     % walk["disagreement"]["note"])
    return "\n".join(lines)


def answer_about(graph_path, name):
    """The link-walked answer. Returns {"answer", "claims",
    "citations", "disagreement", "status", "found"} — the
    same shape as the library's ask(), so the two legs can
    sit side by side. Never raises; a missing graph is a
    plain answer, not a crash."""
    out = {"answer": "", "claims": [], "citations": [],
           "disagreement": None, "status": "", "found": False}
    try:
        graph = load_graph(graph_path)
        walk = walk_about(graph, name)
        out["found"] = walk["found"]
        out["claims"] = walk["claims"]
        out["disagreement"] = walk["disagreement"]
        out["citations"] = [{
            "quote": c["quote"], "file": c["file"],
            "chunk": c["chunk"]} for c in walk["claims"]]
        out["answer"] = render_answer(walk, name)
        out["status"] = ("Walked %d live claim(s) from %d "
                         "node(s)." % (len(walk["claims"]),
                                       len(walk["nodes"])))
        return out
    except Exception as e:
        out["answer"] = ("I could not walk the document graph "
                         "just now (%s) — nothing was changed."
                         % e.__class__.__name__)
        out["status"] = "The graph could not be read."
        return out


def graph_status(graph_path=None):
    """Counts for the GUI and CLI. Never raises."""
    try:
        graph = load_graph(graph_path)
        edges = graph.get("edges", [])
        catches = graph.get("catches", [])
        return {"entities": len(graph.get("entities", {})),
                "edges": len(edges),
                "live": sum(1 for e in edges
                            if e.get("status") == "live"),
                "contested": sum(1 for e in edges
                                 if e.get("status") == "contested"),
                "superseded": sum(1 for e in edges
                                  if e.get("status") == "superseded"),
                "catches": len(catches),
                "status": ("%d entities, %d edges (%d live, "
                           "%d contested, %d superseded), %d "
                           "conflict(s) caught."
                           % (len(graph.get("entities", {})),
                              len(edges),
                              sum(1 for e in edges
                                  if e.get("status") == "live"),
                              sum(1 for e in edges
                                  if e.get("status") == "contested"),
                              sum(1 for e in edges
                                  if e.get("status") == "superseded"),
                              len(catches)))}
    except Exception:
        return {"entities": 0, "edges": 0, "live": 0,
                "contested": 0, "superseded": 0, "catches": 0,
                "status": "The graph could not be read."}
