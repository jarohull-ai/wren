"""Self-directed research loop, attended form (Stage 3 S3-3).

The loop Stage C describes, in its attended form — it asks the
owner in chat; the batch-review shape already has Stage 2's
review list to wait in, so nothing new is needed for that half.

Two plain files, both in self/:

- ``self/still_dont_know.json`` — the research queue, SEPARATE
  from tasks. The per-task "still to figure out" notes
  (tools/tasks.py) stay task notes; this list is the loop's own
  queue. Each question carries its last attempt date, what was
  tried, and a retry date.
- ``self/claim_ledger.json`` — one row per claim: the claim in
  plain words, its source, the date checked, confidence, and
  the unresolved question it still carries.

Rules the loop never breaks (Bunny, 2026-11-12, Q53):

- Files stay passages-only. Findings live in the claim ledger,
  NOT in memory. There is NO memory-writing path in this
  module — it never imports the memory store, never calls
  its append function, never proposes a finding to memory. The
  loop MAY read files (via Ask my files / the document
  library) when it thinks there is helpful info in them —
  reading only.
- Trusted sources ONLY (the existing tools/learn.py list).
  A new source is PROPOSED for the owner — filed on the Stage
  2 review list — never added silently. Proposing touches
  neither the trusted-sources list nor the sources catalog:
  the catalog file is only ever READ here.
- Cross-check what matters: two independent sources. Two
  pages copying each other — same domain — count as ONE.
  Disagreement is described, never averaged: each side keeps
  its own claim row and its own confidence.
- An unverifiable claim is removed, qualified, or recorded
  as unresolved — never presented as fact. Removed rows stay
  in the ledger as a record, but no formatter ever shows
  them.
- Zero invented facts: a claim is only stored when its words
  are verified, separately, against the original document
  that was fetched. A sentence the fetch did not contain is
  a gap, with a retry date — never a finding.

One tick researches exactly ONE open question: the oldest
unanswered, or the one blocking the most work (blocking
count first, then oldest). A tick with nothing due does
nothing and says so.

Stdlib only. Never raises — a failed search, fetch, or file
read is a gap with a retry date, never a crash.
"""

import json
import re
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
QUESTIONS_FILE = SELF_DIR / "still_dont_know.json"
LEDGER_FILE = SELF_DIR / "claim_ledger.json"

DEFAULT_RETRY_DAYS = 7
SINGLE_SOURCE_CONFIDENCE = 60
CROSS_CHECKED_CONFIDENCE = 85
FILE_PASSAGE_CONFIDENCE = 50

CLAIM_STATUSES = ("verified", "qualified", "unresolved", "removed")
QUESTION_STATUSES = ("open", "answered", "unresolved")

_STOPWORDS = frozenset(
    "a an the and or of to in on for is are was were be been it its "
    "this that with by as at from what when where which who how do "
    "does did can could should would will".split())


# ------------------------------------------------------------ helpers

def _today(today=None):
    if today is None:
        return date.today()
    if isinstance(today, date):
        return today
    try:
        return date.fromisoformat(str(today)[:10])
    except ValueError:
        return date.today()


def _parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _content_words(text):
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) >= 3 and w not in _STOPWORDS]


def _domain_of(url):
    host = (url or "").strip().lower()
    host = host.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def _load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


def _save_json(path, data):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _questions_path(base=None):
    return (Path(base) / "still_dont_know.json") if base \
        else QUESTIONS_FILE


def _ledger_path(base=None):
    return (Path(base) / "claim_ledger.json") if base else LEDGER_FILE


def _next_id(rows):
    try:
        return max(int(r.get("id", 0)) for r in rows) + 1
    except (TypeError, ValueError):
        return len(rows) + 1


# ------------------------------------------------- the "still don't know" list

def load_questions(base=None):
    """The research queue, in file order. A missing or corrupt
    file is an empty queue, never a crash."""
    data = _load_json(_questions_path(base), {"questions": []})
    rows = data.get("questions")
    return [dict(r) for r in rows if isinstance(r, dict)] \
        if isinstance(rows, list) else []


def save_questions(rows, base=None):
    return _save_json(_questions_path(base), {"questions": list(rows)})


def list_open_questions(base=None, today=None):
    """Open questions only — answered and unresolved-closed
    ones are not the loop's work any more."""
    return [q for q in load_questions(base)
            if q.get("status", "open") == "open"]


def add_question(question, today=None, base=None, blocking=0,
                 tried=None):
    """Add a question to the research queue. Returns the row.
    Adding the same question twice changes nothing — the open
    row is returned as it stands. This list is separate from
    tasks: it is a research queue, not a task note."""
    day = _today(today)
    question = (question or "").strip()
    if not question:
        return None
    rows = load_questions(base)
    for row in rows:
        if row.get("status", "open") == "open" and \
                _norm(row.get("question", "")) == _norm(question):
            return dict(row)
    try:
        blocking = max(0, int(blocking or 0))
    except (TypeError, ValueError):
        blocking = 0
    row = {"id": _next_id(rows), "question": question,
           "status": "open", "added_date": day.isoformat(),
           "last_attempt_date": None,
           "tried": [str(t) for t in (tried or []) if str(t).strip()],
           "retry_date": None, "blocking": blocking}
    rows.append(row)
    save_questions(rows, base)
    return dict(row)


def find_question(question_id=None, question=None, base=None):
    """One queue row, by id or by exact question text."""
    rows = load_questions(base)
    if question_id is not None:
        try:
            wanted = int(question_id)
        except (TypeError, ValueError):
            wanted = None
        if wanted is not None:
            for row in rows:
                if row.get("id") == wanted:
                    return dict(row)
    if question:
        for row in rows:
            if _norm(row.get("question", "")) == _norm(question):
                return dict(row)
    return None


def record_attempt(question_id, tried, today=None, base=None,
                   retry_days=DEFAULT_RETRY_DAYS):
    """Record what was tried for a question: the last attempt
    date becomes today, the tried list grows, and the retry
    date moves to today + retry_days. Returns the row, or
    None when the id is unknown."""
    day = _today(today)
    rows = load_questions(base)
    for row in rows:
        if row.get("id") == question_id:
            row["last_attempt_date"] = day.isoformat()
            tried_list = list(row.get("tried") or [])
            for item in ([tried] if isinstance(tried, str) else tried or []):
                item = str(item).strip()
                if item and item not in tried_list:
                    tried_list.append(item)
            row["tried"] = tried_list
            try:
                days = int(retry_days)
            except (TypeError, ValueError):
                days = DEFAULT_RETRY_DAYS
            row["retry_date"] = (day + timedelta(days=days)).isoformat()
            save_questions(rows, base)
            return dict(row)
    return None


def mark_answered(question_id, today=None, base=None):
    """Close a question as answered. The retry date is cleared
    — an answered question is never retried."""
    rows = load_questions(base)
    for row in rows:
        if row.get("id") == question_id:
            row["status"] = "answered"
            row["retry_date"] = None
            save_questions(rows, base)
            return dict(row)
    return None


def pick_one_open_question(base=None, today=None, questions=None):
    """The tick's pick: exactly ONE open question. The one
    blocking the most work first; among equals, the oldest
    unanswered. A question whose retry date has not arrived
    yet is not due and is never picked. Returns the row, or
    None when nothing is due."""
    day = _today(today)
    rows = list(questions) if questions is not None \
        else list_open_questions(base)
    due = []
    for row in rows:
        if row.get("status", "open") != "open":
            continue
        retry = _parse_date(row.get("retry_date"))
        if retry is not None and retry > day:
            continue
        due.append(row)
    if not due:
        return None
    def _blocking(r):
        try:
            return -int(r.get("blocking") or 0)
        except (TypeError, ValueError):
            return 0
    due.sort(key=lambda r: (_blocking(r),
                            r.get("added_date") or "9999",
                            r.get("id") or 0))
    return dict(due[0])


# ------------------------------------------------------------ the claim ledger

def load_claims(base=None):
    """Every ledger row, including removed ones (they stay as
    a record — the formatters are what never show them)."""
    data = _load_json(_ledger_path(base), {"claims": []})
    rows = data.get("claims")
    return [dict(r) for r in rows if isinstance(r, dict)] \
        if isinstance(rows, list) else []


def save_claims(rows, base=None):
    return _save_json(_ledger_path(base), {"claims": list(rows)})


def list_claims(base=None, include_removed=False):
    """Ledger rows for display: removed rows excluded unless
    explicitly asked for — a removed claim is never presented
    as a finding."""
    rows = load_claims(base)
    if include_removed:
        return rows
    return [r for r in rows if r.get("status") != "removed"]


def record_finding(claim, source, today=None, base=None, confidence=None,
                   unresolved_question=None, question_id=None,
                   sources=None, disagreement=None, cross_check=None,
                   status="qualified"):
    """Store one finding: claim in plain words, source, date
    checked, confidence, unresolved question. Returns the row,
    or None when the claim or source is empty — an empty claim
    is never a finding. The caller is responsible for having
    verified the claim against its source first; see
    verify_against_document()."""
    day = _today(today)
    claim = (claim or "").strip()
    source = (source or "").strip()
    if not claim or not source:
        return None
    if status not in CLAIM_STATUSES:
        status = "qualified"
    try:
        confidence = int(confidence) if confidence is not None else 0
    except (TypeError, ValueError):
        confidence = 0
    confidence = max(0, min(100, confidence))
    rows = load_claims(base)
    row = {"id": _next_id(rows), "claim": claim, "source": source,
           "sources": list(sources) if sources else [
               {"source": source, "date_checked": day.isoformat()}],
           "date_checked": day.isoformat(),
           "confidence": confidence,
           "unresolved_question": (unresolved_question or "").strip(),
           "question_id": question_id,
           "disagreement": (disagreement or "").strip(),
           "cross_check": (cross_check or "").strip(),
           "status": status}
    rows.append(row)
    save_claims(rows, base)
    return dict(row)


def independent_sources(sources):
    """How many INDEPENDENT sources a list holds: distinct
    domains. Two pages copying each other — same domain —
    count as one. Returns the distinct domains, best first."""
    seen = []
    for entry in sources or []:
        if isinstance(entry, dict):
            url = entry.get("source") or entry.get("url") or ""
        else:
            url = str(entry)
        dom = _domain_of(url)
        if dom and dom not in seen:
            seen.append(dom)
    return seen


def verify_against_document(claim, document_text):
    """The separate verification pass: does the original
    document actually say the claim? True when the claim's
    words are in the document — the claim verbatim, or at
    least 70% of its content words (3+ letters, stopwords
    out). A claim the document does not contain fails here
    and is never stored as a finding."""
    claim = (claim or "").strip()
    text = (document_text or "").lower()
    if not claim or not text:
        return False
    if claim.lower() in text:
        return True
    words = _content_words(claim)
    if not words:
        return False
    found = sum(1 for w in words if w in text)
    return found / len(words) >= 0.7


def extract_claim(document_text, question):
    """Pull the claim out of a fetched document: the sentence
    that best answers the question — most question content
    words in it. Returns the sentence, or None when no
    sentence in the document is about the question at all.
    The claim is always the document's own words, never
    invented: a document with no answering sentence is a
    gap, not a finding."""
    text = (document_text or "").strip()
    if not text:
        return None
    query_words = set(_content_words(question))
    if not query_words:
        return None
    best = None
    best_score = 0
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        sentence = " ".join(sentence.split())
        if len(sentence) < 10 or len(sentence) > 500:
            continue
        score = len(set(_content_words(sentence)) & query_words)
        if score > best_score:
            best_score = score
            best = sentence
    return best if best_score >= 1 else None


def resolve_unverifiable(claim_id, action, base=None):
    """An unverifiable claim ends removed, qualified, or
    recorded unresolved — never presented as fact. Returns
    the row, or None when the id is unknown or the action is
    not one of those three."""
    if action not in ("removed", "qualified", "unresolved"):
        return None
    rows = load_claims(base)
    for row in rows:
        if row.get("id") == claim_id:
            row["status"] = action
            if action == "unresolved" and not row.get("unresolved_question"):
                row["unresolved_question"] = row.get("claim", "")
            save_claims(rows, base)
            return dict(row)
    return None


def format_claim(row):
    """One ledger row in plain words. Removed rows are never
    formatted — they are not findings. Qualified and
    unresolved rows are labelled as not certain, in plain
    words, so they are never read as fact."""
    if not isinstance(row, dict) or row.get("status") == "removed":
        return ""
    claim = (row.get("claim") or "").strip()
    source = (row.get("source") or "").strip()
    when = row.get("date_checked") or ""
    confidence = row.get("confidence")
    status = row.get("status") or "qualified"
    line = "%s (from %s, checked %s, confidence %s%%)" % (
        claim, source, when, confidence)
    if status == "verified":
        if row.get("cross_check"):
            line += " — %s." % row["cross_check"]
    elif status == "qualified":
        line += " — not certain yet"
        if row.get("cross_check"):
            line += ": %s" % row["cross_check"]
        line += "."
    elif status == "unresolved":
        line += " — unresolved, not a fact"
        if row.get("unresolved_question"):
            line += ": %s" % row["unresolved_question"]
        line += "."
    if row.get("disagreement"):
        line += " Disagreement: %s" % row["disagreement"]
    return line


def format_ledger(rows=None, base=None):
    """The ledger in plain words — removed rows never shown,
    everything else labelled by what it is."""
    rows = list(rows) if rows is not None else list_claims(base)
    lines = [format_claim(r) for r in rows]
    lines = [line for line in lines if line]
    if not lines:
        return "The claim ledger is empty — nothing has been verified yet."
    return "\n".join(lines)


def format_gap(question_row, reason):
    """A gap in plain words: what was tried, when it will be
    retried. A gap is a gap — never dressed up as a finding."""
    question = (question_row or {}).get("question", "")
    retry = (question_row or {}).get("retry_date") or "not set"
    return ("Still don't know: %s — %s. I will try again on %s."
            % (question, reason, retry))


def summarize_for_chat(result):
    """One or two plain lines for the thought tray, from a
    research_one()/tick() result — what was found, or what
    could not be verified. Never presents an unverified thing
    as fact: a qualified claim is labelled "not certain yet"
    (format_claim does that), and a gap stays a gap. None
    when there is nothing to say (nothing was due, or the
    question was unknown). Never raises."""
    try:
        if not isinstance(result, dict):
            return None
        status = result.get("status") or ""
        if status in ("nothing_due", "unknown_question"):
            return None
        question = (result.get("question") or "").strip()
        claims = result.get("claims") or []
        if status in ("found", "found_in_files") and claims:
            first = format_claim(claims[0])
            if not first:
                return None
            where = (" in your files"
                     if status == "found_in_files" else "")
            return "I looked into %r%s: %s" % (question, where, first)
        message = (result.get("message") or "").strip()
        if status in ("gap", "no_trusted_source", "failed") and message:
            return message
        return None
    except Exception:
        return None


# ------------------------------------------------- trusted sources, read-only

def _trusted_sources(sources_path=None):
    """The approved sources, READ ONLY. This module never
    writes the sources catalog — proposing a source files a
    review entry instead (see propose_new_source)."""
    try:
        from tools import learn
        return learn.trusted_sources(sources_path)
    except Exception:
        return []


def _catalog_names(sources_path=None):
    """Every name in the sources catalog (proposed and
    approved), read only — so a proposed source is recognised
    and never proposed twice."""
    try:
        from tools import learn
        return {(r.get("name") or "").strip().lower()
                for r in learn.load_sources(sources_path)}
    except Exception:
        return set()


def _trusted_source_for_domain(domain, trusted):
    domain = (domain or "").strip().lower()
    if domain.startswith("www."):
        domain = domain[4:]
    for src in trusted or []:
        tdom = _domain_of(src.get("url", ""))
        if tdom and (domain == tdom or domain.endswith("." + tdom)):
            return src
    return None


def propose_new_source(name, url, covers, base=None, sources_path=None):
    """Propose a new source for the owner — NEVER added
    silently. The proposal goes on the Stage 2 review list
    (tools/permissions.py), where the owner says yes to that
    exact source or not. The sources catalog and the
    trusted-sources list are NOT touched here: after this
    call they are byte-identical to before it. Returns
    {"ok", "name", "message", "already_known"}."""
    name = (name or "").strip()
    url = (url or "").strip()
    covers = (covers or "").strip()
    if not name or not url:
        return {"ok": False, "name": name or None,
                "message": "A source needs a name and an address first.",
                "already_known": False}
    trusted = _trusted_sources(sources_path)
    if _trusted_source_for_domain(_domain_of(url), trusted) is not None:
        return {"ok": False, "name": name,
                "message": "%s is already a trusted source." % name,
                "already_known": True}
    if name.lower() in _catalog_names(sources_path):
        return {"ok": False, "name": name,
                "message": "%s is already in the source catalog — "
                           "it is proposed, not trusted." % name,
                "already_known": True}
    try:
        from tools import permissions as perm
        perm.ensure_review(
            decision="Approve %s (%s) as a trusted research source?"
                     % (name, url),
            did_instead=("Left it unused — research used only "
                         "trusted sources."),
            needs=("Your yes for that exact source (%s, covers %s) "
                   "before it is ever used for research." % (name, covers)),
            job_id="research-loop", level="ASK", base=base)
    except Exception:
        pass
    return {"ok": True, "name": name,
            "message": ("I found %s (%s) — it covers %s. It is only "
                        "proposed, not trusted: it is on the review "
                        "list for your yes, and research will not "
                        "use it until then." % (name, url, covers)),
            "already_known": False}


# ------------------------------------------------------------ the research run

def _default_search(query):
    from tools import research
    return research.search(query)


def _default_fetch(url):
    from tools import research
    return research.fetch(url)


def _default_file_search(question):
    """Ask my files, read-only: passages from the owner's own
    documents. Returns the document_library.ask() dict, or
    None when the library is not usable here. Nothing from
    files is ever proposed to memory — the passages are
    ledger rows, nothing more."""
    try:
        from tools import document_library as lib
        return lib.ask(None, question)
    except Exception:
        return None


def research_one(question_id=None, question=None, today=None, base=None,
                 search_fn=None, fetch_fn=None, file_search_fn=None,
                 sources_path=None, retry_days=DEFAULT_RETRY_DAYS):
    """Research ONE question, end to end. Returns a result
    dict {"ok", "status", "question", "claims", "gap",
    "proposed_sources", "message"}.

    status: "found" (verified or qualified finding stored),
    "found_in_files" (only the owner's files had it),
    "gap" (nothing verified — retry date set),
    "no_trusted_source", "failed", "unknown_question".

    The loop NEVER writes to memory: findings go to the claim
    ledger, gaps go to the queue with a retry date, new
    sources go to the review list. A failed search, fetch, or
    file read is a gap, never a crash and never an invented
    finding."""
    day = _today(today)
    row = None
    if question_id is not None:
        row = find_question(question_id=question_id, base=base)
    if row is None and question:
        row = find_question(question=question, base=base)
    if row is None:
        return {"ok": False, "status": "unknown_question",
                "question": question or "",
                "claims": [], "gap": None, "proposed_sources": [],
                "message": "That question is not in the research queue."}
    qtext = row["question"]
    tried = []
    proposed = []
    claims = []

    def _gap(reason, status="gap"):
        record_attempt(row["id"], tried, today=day, base=base,
                       retry_days=retry_days)
        fresh = find_question(question_id=row["id"], base=base) or row
        return {"ok": False, "status": status, "question": qtext,
                "claims": claims, "gap": format_gap(fresh, reason),
                "proposed_sources": proposed,
                "message": format_gap(fresh, reason)}

    # --- files first, read-only: her own documents may already
    # have it, and a file passage is a finding, not a guess.
    file_claims = []
    if file_search_fn is not None:
        try:
            found = file_search_fn(qtext)
        except Exception:
            found = None
        tried.append("asked my files")
        if isinstance(found, dict) and not found.get("abstained") \
                and found.get("claims"):
            for item in found["claims"]:
                if not isinstance(item, dict):
                    continue
                quote = (item.get("quote") or "").strip()
                fname = (item.get("file") or "").strip()
                if not quote or not fname:
                    continue
                file_claims.append(record_finding(
                    quote, "file: %s" % fname, today=day, base=base,
                    confidence=FILE_PASSAGE_CONFIDENCE,
                    unresolved_question=qtext, question_id=row["id"],
                    sources=[{"source": "file: %s" % fname,
                              "date_checked": day.isoformat()}],
                    cross_check="from your own files — a passage, "
                                "not a web check",
                    status="qualified"))
            file_claims = [c for c in file_claims if c]
            claims.extend(file_claims)


    def _file_only():
        record_attempt(row["id"], tried, today=day, base=base,
                       retry_days=retry_days)
        mark_answered(row["id"], today=day, base=base)
        return {"ok": True, "status": "found_in_files",
                "question": qtext, "claims": claims,
                "gap": None, "proposed_sources": proposed,
                "message": format_ledger(claims)}

    # --- web: trusted sources only.
    search = search_fn or _default_search
    fetch = fetch_fn or _default_fetch
    try:
        result = search(qtext)
    except Exception as exc:
        tried.append("web search failed (%s)" % exc)
        if claims:
            return _file_only()
        return _gap("the web search failed, and nothing was made up "
                    "in its place")
    if not isinstance(result, dict) or not result.get("ok"):
        tried.append("web search failed (%s)"
                     % ((result or {}).get("error") or "no results"))
        if claims:
            return _file_only()
        return _gap("the web search returned nothing usable")
    hits = [h for h in (result.get("results") or [])
            if isinstance(h, dict)]
    trusted = _trusted_sources(sources_path)
    if not trusted:
        tried.append("no trusted source approved yet")
        if claims:
            return _file_only()
        return _gap("no trusted source has been approved yet, so "
                    "nothing was learned from the web",
                    status="no_trusted_source")
    trusted_hits = []
    for hit in hits:
        src = _trusted_source_for_domain(
            hit.get("source") or _domain_of(hit.get("url", "")), trusted)
        if src is not None:
            trusted_hits.append((hit, src))
    # A hit from a source nobody approved is never learned
    # from — but it may be worth proposing to the owner.
    for hit in hits:
        domain = (hit.get("source")
                  or _domain_of(hit.get("url", ""))).strip().lower()
        if not domain:
            continue
        if _trusted_source_for_domain(domain, trusted) is not None:
            continue
        if domain.lower() in _catalog_names(sources_path):
            continue
        name = (hit.get("source") or domain).strip()
        prop = propose_new_source(
            name, hit.get("url") or ("https://%s/" % domain),
            "research results for this question", base=base,
            sources_path=sources_path)
        if prop.get("ok"):
            proposed.append(prop["name"])
    if not trusted_hits:
        tried.append("searched the web — no trusted source had it")
        if claims:
            return _file_only()
        return _gap("the results came from no trusted source, so "
                    "nothing was learned from them")
    # --- fetch + extract, then verify separately against the
    # original document. Try trusted hits in order until one
    # fetches and answers.
    fetched = []  # (hit, source_row, text)
    for hit, src in trusted_hits:
        url = (hit.get("url") or "").strip()
        if not url:
            continue
        try:
            page = fetch(url)
        except Exception as exc:
            tried.append("fetch of %s failed (%s)" % (url, exc))
            continue
        if not isinstance(page, dict) or not page.get("ok"):
            tried.append("fetch of %s failed (%s)"
                         % (url, (page or {}).get("error") or "no text"))
            continue
        text = (page.get("text") or "").strip()
        if not text:
            tried.append("fetch of %s came back empty" % url)
            continue
        tried.append("fetched %s" % url)
        fetched.append((hit, src, text))
        if len(fetched) >= 2:
            break
    if not fetched:
        if claims:
            return _file_only()
        return _gap("no trusted page could be fetched")
    first_hit, first_src, first_text = fetched[0]
    claim_text = extract_claim(first_text, qtext)
    if not claim_text:
        if claims:
            return _file_only()
        return _gap("the trusted page was fetched but did not "
                    "answer the question")
    if not verify_against_document(claim_text, first_text):
        return _gap("the claim could not be verified against the "
                    "original document, so it was not stored")
    # --- cross-check: a second INDEPENDENT source (different
    # domain — two pages copying each other count as one).
    second = None
    for hit, src, text in fetched[1:]:
        if _domain_of(hit.get("url", "")) == \
                _domain_of(first_hit.get("url", "")):
            continue
        second = (hit, src, text)
        break
    sources_list = [{"source": first_hit.get("url", ""),
                     "date_checked": day.isoformat()}]
    if second is not None:
        second_hit, _second_src, second_text = second
        sources_list.append({"source": second_hit.get("url", ""),
                             "date_checked": day.isoformat()})
        if verify_against_document(claim_text, second_text):
            row_claim = record_finding(
                claim_text, first_hit.get("url", ""), today=day,
                base=base, confidence=CROSS_CHECKED_CONFIDENCE,
                unresolved_question="", question_id=row["id"],
                sources=sources_list,
                cross_check="two independent sources agree",
                status="verified")
            if row_claim:
                claims.append(row_claim)
        else:
            # Disagreement is described, never averaged: the
            # second page's own sentence becomes its own row,
            # each side keeping its own confidence.
            other_claim = extract_claim(second_text, qtext)
            disagreement = (
                "%s says %r, while %s says %r — the two sources "
                "disagree, so neither is presented as settled."
                % (first_hit.get("source") or first_hit.get("url", ""),
                   claim_text,
                   second_hit.get("source") or second_hit.get("url", ""),
                   other_claim or "nothing that answers the question"))
            row_claim = record_finding(
                claim_text, first_hit.get("url", ""), today=day,
                base=base, confidence=SINGLE_SOURCE_CONFIDENCE,
                unresolved_question=qtext, question_id=row["id"],
                sources=[sources_list[0]], disagreement=disagreement,
                cross_check="one trusted source only — a second "
                            "source disagrees",
                status="qualified")
            if row_claim:
                claims.append(row_claim)
            if other_claim and verify_against_document(other_claim,
                                                       second_text):
                other_row = record_finding(
                    other_claim, second_hit.get("url", ""), today=day,
                    base=base, confidence=SINGLE_SOURCE_CONFIDENCE,
                    unresolved_question=qtext, question_id=row["id"],
                    sources=[sources_list[1]],
                    disagreement=disagreement,
                    cross_check="one trusted source only — a second "
                                "source disagrees",
                    status="qualified")
                if other_row:
                    claims.append(other_row)
    else:
        row_claim = record_finding(
            claim_text, first_hit.get("url", ""), today=day,
            base=base, confidence=SINGLE_SOURCE_CONFIDENCE,
            unresolved_question=qtext, question_id=row["id"],
            sources=sources_list,
            cross_check="one trusted source only — not yet "
                        "cross-checked",
            status="qualified")
        if row_claim:
            claims.append(row_claim)
    if not claims:
        return _gap("the finding could not be stored")
    record_attempt(row["id"], tried, today=day, base=base,
                   retry_days=retry_days)
    mark_answered(row["id"], today=day, base=base)
    return {"ok": True, "status": "found", "question": qtext,
            "claims": claims, "gap": None,
            "proposed_sources": proposed,
            "message": format_ledger(claims)}


def tick(base=None, today=None, search_fn=None, fetch_fn=None,
         file_search_fn=None, sources_path=None,
         retry_days=DEFAULT_RETRY_DAYS):
    """One loop tick: pick exactly ONE open question and
    research it. Nothing due means nothing researched and
    nothing changed. Returns the research_one() result, or
    {"ok": False, "status": "nothing_due", ...}."""
    day = _today(today)
    picked = pick_one_open_question(base=base, today=day)
    if picked is None:
        return {"ok": False, "status": "nothing_due", "question": "",
                "claims": [], "gap": None, "proposed_sources": [],
                "message": "Nothing is due — the research queue "
                           "has no open question waiting."}
    return research_one(question_id=picked["id"], today=day, base=base,
                        search_fn=search_fn, fetch_fn=fetch_fn,
                        file_search_fn=file_search_fn,
                        sources_path=sources_path, retry_days=retry_days)
