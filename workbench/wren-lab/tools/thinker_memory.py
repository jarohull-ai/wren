"""The thinker's own memory-read path (Stage 3 S3-6, Nov 12 ~03:25
CST — Bunny: Wren must be able to reach its OWN memory whenever
it wants, so it can think about things whenever it wants — about
its past and the people around it).

This is NOT retrieval for answering a question. It is the
brain's self-directed access: given a thought — including QUIET
thinking with NO question in front of it — it returns the
relevant LIVE memory rows, the people-book entries, and the
relationship-record notes (the desk's per-contact stance notes
count as relationship record here), so the thinker has
something real to think about.

Rules, held exactly as in learn_turn:

- Forgotten topics NEVER surface here. A row, a person note,
  or a stance note about a hidden topic is held back, using
  the same one-match rule (forever_memory.is_topic_hidden)
  the rest of the app agrees on. A forgotten fact is held
  back here exactly as in learn_turn.
- Master OFF kills all of it: the read path returns nothing
  when master is off.
- NO new switch for the read path itself: memory is already
  always-on, and this is the brain's self-directed access,
  not a switch.
- The read path is available to the SECOND model when the
  mode is "together" — the thinker's context includes memory
  whichever model generates the thought — and to the
  board/decider tick (Stage 3 S3-7, the base read path).
- GRAPH LEG (Stage 3 S3-8): the thinker can also consult
  the memory graph on its own initiative — the person a
  thought is about, their live facts from their per-person
  page, and whether their edges are still valid now. Same
  Master-off kill, same forget-marker handling: a person
  about a forgotten topic never surfaces, and a fact about
  one never does either.

Stdlib only. Never raises: a failed read is empty lists with
a plain reason, never a crash, never a made-up memory.
"""

import re

_WORD_RE = re.compile(r"[a-z0-9']+")

_STOPWORDS = frozenset(
    "a an the and or of to in on for with is are was were be been "
    "i you he she it we they me him her us them my your his its our "
    "their this that these those what when where who why how do does "
    "did can could should would will shall not no yes if then than "
    "so as at by from about into over after before between".split())


def _words(text):
    """Content words, lowercased, stopwords dropped — the same
    shape as the hidden-topic matcher's tokens, so scoring and
    hiding agree on what counts as 'about' a topic."""
    return {w for w in _WORD_RE.findall((text or "").lower())
            if w not in _STOPWORDS and len(w) > 2}


def _score_row(row, thought_words):
    """Relevance of one live row to the thought: shared content
    words. Quiet thinking (no thought words) scores zero for
    every row, so the newest rows win instead."""
    if not thought_words:
        return 0
    text = "%s %s" % (row.get("topic") or "", row.get("text") or "")
    return len(_words(text) & thought_words)


def _row_out(row):
    return {"id": row.get("id"), "text": row.get("text") or "",
            "topic": row.get("topic") or "",
            "kind": row.get("kind") or "",
            "date": row.get("date") or row.get("created") or ""}


def read_for_thinker(thought=None, context="", switches=None,
                     store=None, people=None, contacts_root=None,
                     limit_memories=5, limit_people=3,
                     limit_relationships=3, relationship_base=None):
    """What the thinker remembers that bears on this thought —
    or, with no thought at all (quiet thinking), the most
    recent live memories, so there is always something real
    to think about. Returns {"memories", "people",
    "relationships", "graph", "thought", "killed_by"}.

    ``graph`` (Stage 3 S3-8) is the graph leg: the people
    this thought names, each with their live facts from
    their per-person page and whether their edges are still
    valid now — the thinker consulting the graph on its own
    initiative, under the same master-off kill and the
    same forget-marker handling as the rest of the read.

    - ``thought`` is the thought text (or None for quiet
      thinking); ``context`` is extra words to match on.
    - ``store`` / ``people`` are test hooks: a loaded memory
      store and a loaded people book. Without them the live
      files are read.
    - ``contacts_root`` is the desk root for the stance notes
      (a test hook; the live desk otherwise).
    - ``relationship_base`` is the tree root for the
      owner-companion feeling record (a test hook; the live
      tree otherwise).
    - ``killed_by`` names the kill when the path returns
      nothing ("Master switch is OFF"),
      else None.

    Hidden-topic rows, hidden people, and stance notes about
    a forgotten topic are held back — never returned, never
    named. The marker topics themselves are never listed.
    Never raises."""
    empty = {"memories": [], "people": [], "relationships": [],
             "graph": [], "retrieved": [], "thought": thought,
             "killed_by": None}
    try:
        s = switches or {}
        if s.get("master") is False:
            out = dict(empty)
            out["killed_by"] = "Master switch is OFF"
            return out
        from tools import forever_memory as fm
        if store is None:
            try:
                store = fm.load_memories()
            except Exception:
                store = fm.empty_store()
        if people is None:
            try:
                people = fm.load_people()
            except Exception:
                people = fm.empty_people()
        thought_text = (thought or "").strip()
        extra = (context or "").strip()
        thought_words = _words(thought_text + " " + extra)
        # Live rows only, hidden-topic markers never included
        # (live_rows already drops the markers), and any row
        # about a forgotten topic held back by the same rule
        # learn_turn uses.
        try:
            rows = fm.live_rows(store)
        except Exception:
            rows = []
        scored = []
        for row in rows:
            try:
                text = row.get("text") or ""
                topic = row.get("topic") or ""
                if fm.is_topic_hidden(store, text):
                    continue
                if topic and fm.is_topic_hidden(store, topic):
                    continue
                score = _score_row(row, thought_words)
                # Sight memory (V40.7): a stored sight
                # surfaces only when it bears on the thought
                # — quiet thinking (no thought words) must
                # not drown in every sight Wren ever saw.
                if row.get("kind") == "sight" and score == 0:
                    continue
                scored.append((score, row.get("id") or 0, row))
            except Exception:
                continue
        if thought_words:
            scored.sort(key=lambda t: (-t[0], -t[1]))
        else:
            # Quiet thinking: the most recent rows first.
            scored.sort(key=lambda t: -t[1])
        memories = [_row_out(r) for _s, _i, r in scored[:limit_memories]]
        # Preference leg (V40.7): when the thought names a
        # choice, the stored preference for it leads the
        # memories — so the brain uses what the owner said
        # they prefer instead of guessing. Only preferences
        # the keyword leg did not already surface.
        try:
            prefs = fm.preferences_for(
                store, thought_text + " " + extra)
            seen_ids = {m.get("id") for m in memories}
            pref_outs = []
            for row in prefs:
                if row.get("id") in seen_ids:
                    continue
                pref_outs.append(_row_out(row))
                seen_ids.add(row.get("id"))
            memories = (pref_outs + memories)[:limit_memories]
        except Exception:
            pass
        # Hybrid leg (V40.7 Slice 3): the unified retrieval —
        # BM25 + dense where an embedder is available, else
        # keyword + recency/importance — as its OWN key, so
        # the keyword leg above stays exactly as it was and
        # this leg only ADDS rows it missed (a stemmed match
        # the plain word-overlap leg cannot see, for
        # example). Same gates: a hidden topic never
        # surfaces, and a sight surfaces only when it bears
        # on the thought — quiet thinking is not drowned in
        # sights. The relevance bar for SPEAKING (Slice 2)
        # is untouched: this is a read, not a voice.
        retrieved = []
        try:
            from tools import thinking as _thinkmod
            seen_ids = {m.get("id") for m in memories}
            seen_texts = {m.get("text") for m in memories}
            for hit in _thinkmod.retrieve(
                    thought_text + " " + extra, store=store,
                    top_k=3, people=people,
                    graph_leg=False) or []:
                try:
                    text = (hit.get("text") or "").strip()
                    if not text or text in seen_texts:
                        continue
                    if hit.get("id") is not None \
                            and hit.get("id") in seen_ids:
                        continue
                    if fm.is_topic_hidden(store, text):
                        continue
                    # No extra bearing check here: this leg only
                    # returns rows the retrieval itself deemed
                    # relevant (stemmed, above its abstention
                    # threshold) — that IS the bearing test.
                    # The keyword leg above needs its own gate
                    # because it lists rows regardless of score;
                    # this leg never does.
                    retrieved.append({
                        "id": hit.get("id"),
                        "text": text,
                        "topic": "",
                        "kind": hit.get("kind") or "",
                        "date": hit.get("date") or "",
                        "source": hit.get("source") or ""})
                    seen_texts.add(text)
                    if hit.get("id") is not None:
                        seen_ids.add(hit.get("id"))
                except Exception:
                    continue
        except Exception:
            retrieved = []
        # People: hidden records never surface, and a person
        # (or one of their notes) about a forgotten topic is
        # held back the same way.
        people_out = []
        try:
            for record in fm.list_people(people):
                try:
                    name = record.get("name") or ""
                    if not name:
                        continue
                    if fm.is_topic_hidden(store, name):
                        continue
                    notes = []
                    for note in record.get("notes") or []:
                        if note and not fm.is_topic_hidden(store, note):
                            notes.append(note)
                    people_out.append(
                        {"name": name, "notes": notes,
                         "last_seen": record.get("last_seen") or ""})
                    if len(people_out) >= limit_people:
                        break
                except Exception:
                    continue
        except Exception:
            people_out = []
        # Relationship record: the desk's per-contact stance
        # notes — Wren's own judgement, changeable any time.
        # Only contacts WITH a stance note, and a stance about
        # a forgotten topic is held back, never quoted.
        relationships = []
        try:
            from tools import desk as deskmod
            for contact in deskmod.list_contacts(root=contacts_root):
                try:
                    stance = (contact.get("stance") or "").strip()
                    if not stance:
                        continue
                    if fm.is_topic_hidden(store, stance):
                        continue
                    relationships.append(
                        {"name": contact.get("name") or "",
                         "kind": contact.get("kind") or "",
                         "stance": stance})
                    if len(relationships) >= limit_relationships:
                        break
                except Exception:
                    continue
        except Exception:
            relationships = []
        # The owner-companion record (Stage 5 S1): Wren's own
        # feeling about the owner joins the desk stance notes
        # as one more relationship — only when there is a
        # feeling to carry, and only while the limit has room.
        # A brushed-off feelings topic stays silent (the
        # summary line already returns "" for it), and the
        # record never names a forgotten topic.
        if len(relationships) < limit_relationships:
            try:
                from tools import relationship as relmod
                feel = relmod.summary_line(base=relationship_base)
                if feel:
                    relationships.append(
                        {"name": "the owner", "kind": "owner",
                         "stance": feel})
            except Exception:
                pass
        # Graph leg (Stage 3 S3-8): the thinker consults the
        # memory graph on its own initiative — the people this
        # thought names, their live facts from their
        # per-person page, and whether their edges are still
        # valid now. Same master-off kill as above (this
        # code is only reached when the kill did not fire),
        # same forget-marker handling: a person about a
        # forgotten topic never surfaces, and a fact about
        # one never does either. A failed graph read is an
        # empty leg, never a crash and never a made-up page.
        graph_out = []
        try:
            from tools import memory_graph as _mg
            graph = _mg.build_graph(store, people)
            from datetime import date as _date
            today = _date.today().isoformat()
            try:
                valid_now = _mg.edges_at(graph, today)
                valid_ids = set()
                for edge in valid_now:
                    valid_ids.add(edge.get("from"))
                    valid_ids.add(edge.get("to"))
            except Exception:
                valid_ids = set()
            seen_people = []
            for node in graph.get("nodes") or []:
                try:
                    if node.get("kind") != "person":
                        continue
                    attrs = node.get("attrs") or {}
                    first = (attrs.get("first") or "").lower()
                    name = (attrs.get("name") or
                            node.get("label") or "")
                    if not name or not first:
                        continue
                    if first not in thought_words:
                        continue
                    if fm.is_topic_hidden(store, name):
                        continue
                    if name in seen_people:
                        continue
                    seen_people.append(name)
                    facts = []
                    for row in _mg.fact_rows_for(graph, node):
                        text = (row.get("text") or "").strip()
                        if not text:
                            continue
                        if fm.is_topic_hidden(store, text):
                            continue
                        facts.append(text)
                        if len(facts) >= 3:
                            break
                    graph_out.append(
                        {"person": name,
                         "facts": facts,
                         "valid_now": node.get("id") in valid_ids})
                    if len(graph_out) >= limit_people:
                        break
                except Exception:
                    continue
        except Exception:
            graph_out = []
        return {"memories": memories, "people": people_out,
                "relationships": relationships, "graph": graph_out,
                "retrieved": retrieved,
                "thought": thought_text or None, "killed_by": None}
    except Exception:
        return dict(empty)


def format_context(read_result, max_lines=8):
    """The read result as a short text block for the thinker's
    generation prompt — or "" when there is nothing to carry.
    Plain lines, each one a real row, person, or stance note,
    so the model words a thought from memory, never from
    invention. Never raises."""
    try:
        result = read_result or {}
        lines = []
        for row in result.get("memories") or []:
            text = (row.get("text") or "").strip()
            if text:
                lines.append("Memory: %s" % text)
        for row in result.get("retrieved") or []:
            text = (row.get("text") or "").strip()
            if text:
                lines.append("Memory: %s" % text)
        for person in result.get("people") or []:
            name = (person.get("name") or "").strip()
            notes = [n for n in (person.get("notes") or []) if n]
            if name and notes:
                lines.append("Person %s: %s" % (name, "; ".join(notes)))
            elif name:
                lines.append("Person: %s" % name)
        for rel in result.get("relationships") or []:
            stance = (rel.get("stance") or "").strip()
            name = (rel.get("name") or "").strip()
            if stance and name:
                lines.append("Relationship with %s: %s" % (name, stance))
        for entry in result.get("graph") or []:
            name = (entry.get("person") or "").strip()
            facts = [f for f in (entry.get("facts") or []) if f]
            if not name:
                continue
            if facts:
                lines.append("From %s's page: %s"
                             % (name, "; ".join(facts)))
            else:
                lines.append("From %s's page: nothing filed."
                             % name)
        if not lines:
            return ""
        lines = lines[:max_lines]
        return ("What you remember that bears on this thought:\n"
                + "\n".join("- " + line for line in lines))
    except Exception:
        return ""
