"""SQLite memory store for Wren PC (Stage 1, automation design pass
§2 "Memory, storage move").

Wren PC kept its forever memory in plain JSON (`self/memories.json`)
while the other three builds were SQLite. JSON worked at this
scale, but it meant no full-text index (BM25-lite is in-process),
no transactions, whole-file loads, no indexed lookup — and the
vector leg kept its vectors in a SEPARATE cache file
(`self/vector_cache.json`, keyed by a hash of the text), which
drifts: a row edited in place re-embeds, but a deleted row's
vector lingers in the cache, and nothing ties a vector to the
row it came from.

This module moves the store to SQLite, in the shape of the
shared design:

  * one `rows` table holding every row the JSON store held — live
    AND cold AND hidden (no-fade: nothing is left behind, and
    nothing is ever deleted by the move);
  * a real FTS5 index over (text, topic, prefix) — the keyword leg
    becomes a real indexed lookup, with the in-process BM25-lite
    kept as the fallback when there is no database;
  * a vector column ON the row (`embedding` BLOB + `embedding_hash`)
    — the vector lives with its row, keyed by row id, and is
    invalidated the moment the row's text or prefix changes, so
    the separate cache file and its drift are gone;
  * transactions: a save writes the whole store atomically, so a
    crash mid-save cannot leave half a memory behind;
  * a deterministic contextual prefix per row (`prefix` column,
    rendered by tools/memory_prefix.py — derived data, rebuildable).

The JSON file is NEVER deleted or overwritten by the move: it
stays as the rollback. A failed migration leaves the working
JSON store untouched and says so (the database is built at a
temp path, verified, and only then moved into place).

How the two backends coexist: tools/forever_memory.py keeps its
dict-shaped store API — every reader/writer path (chat recall,
history search, day review, backup/export, soak/digest) works
on the same dict. `load_memories()` / `save_memories()` route
by path: a `.db` path (or the default path once `self/memories.db`
exists) goes through here; anything else stays JSON. The dict
returned for a SQLite-backed store carries its database path, so
retrieval can use the FTS5 index and the stored vectors; a plain
dict behaves exactly as before.

Stdlib only (sqlite3). Never raises on load; save raises OSError
on failure like the JSON atomic save; migrate() reports in its
return dict and never raises.
"""

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

from tools import memory_prefix

SCHEMA_VERSION = 1

# Row columns, in table order. merged_from / access_days are JSON
# text; is_hidden_topic_marker is 0/1; embedding is a BLOB of
# 384 little-endian float32 values (or NULL when unembedded);
# embedding_hash is the sha256 of the exact text the vector was
# made from (prefix + " " + text) — a vector is trusted only
# when the hash still matches.
ROW_COLUMNS = (
    "id", "kind", "text", "importance", "confidence", "frequency",
    "status", "tier", "created", "valid_from", "valid_to",
    "superseded_by", "merged_into", "source", "topic", "hidden_at",
    "relation", "identity_field", "polarity",
    "is_hidden_topic_marker", "confirmations", "merged_from",
    "access_days", "person", "prefix", "embedding",
    "embedding_hash", "extras",
)

# Content fields the migration hash covers: everything that is a
# memory, not derived data. prefix / embedding / embedding_hash
# are derived (rebuildable, re-embeddable) and are NOT hashed.
HASH_FIELDS = tuple(c for c in ROW_COLUMNS
                    if c not in ("prefix", "embedding",
                                 "embedding_hash"))

_DEFAULTS = {
    "id": 0, "kind": "semantic", "text": "", "importance": 0,
    "confidence": 0, "frequency": 0, "status": "live",
    "tier": "warm", "created": "", "valid_from": "",
    "valid_to": None, "superseded_by": None, "merged_into": None,
    "source": "", "topic": "", "hidden_at": None, "relation": None,
    "identity_field": None, "polarity": None,
    "is_hidden_topic_marker": False, "confirmations": 0,
    "merged_from": [], "access_days": [], "person": None,
    "extras": {},
}

# Keys a JSON row may carry that have no column of their own.
# They round-trip in the extras JSON column, so a row that
# carries a field this module has never seen still comes back
# byte-identical in content.
_KNOWN_KEYS = set(HASH_FIELDS) | {"prefix"}


# The columns a loaded row dict is built from: every column
# except the derived embedding pair (vectors are read through
# load_stored_vectors, never as part of the row dict).
DB_COLUMNS = tuple(c for c in ROW_COLUMNS
                   if c not in ("embedding", "embedding_hash"))


def _norm_row(row):
    """A row dict normalised for hashing: every content field
    present, missing ones filled with their defaults, extras
    folded in as sorted key/value pairs. Two rows with the same
    memory content normalise identically, whichever store they
    came from."""
    row = row or {}
    out = {}
    for key in HASH_FIELDS:
        value = row.get(key, _DEFAULTS[key])
        if key in ("merged_from", "access_days"):
            value = list(value) if isinstance(value, list) else []
        elif key == "is_hidden_topic_marker":
            value = bool(value)
        elif key == "person":
            value = (value or None) if isinstance(value, str) else value
        out[key] = value
    extras = {}
    if isinstance(row.get("extras"), dict):
        extras.update(row["extras"])
    for key, value in row.items():
        if key not in _KNOWN_KEYS and key != "extras":
            extras[key] = value
    out["extras"] = {k: extras[k] for k in sorted(extras)}
    return out


def row_content_hash(row):
    """sha256 of one row's canonical content JSON. Derived fields
    (prefix, embedding) are excluded: a re-embed or a prefix
    rebuild must not change a row's content hash."""
    canon = json.dumps(_norm_row(row), sort_keys=True,
                       ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def store_content_hash(rows):
    """One hash for a whole store: the sorted per-row hashes,
    joined. Row order never matters; a missing or extra row
    always changes it."""
    hashes = sorted(row_content_hash(r) for r in (rows or []))
    return hashlib.sha256("\n".join(hashes).encode("utf-8")).hexdigest()


def embedding_text_hash(prefix, text):
    """The hash a stored vector is tied to: the exact text it was
    embedded from (prefix + " " + text, normalised). A vector is
    trusted only while this still matches the row."""
    raw = " ".join(((prefix or "") + " " + (text or "")).split())
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _pack_floats(vec):
    """A 384-float vector -> little-endian float32 bytes."""
    import struct

    return struct.pack("<%df" % len(vec), *[float(x) for x in vec])


def _unpack_floats(blob):
    """float32 bytes -> a list of floats, or None when the blob
    is not a whole number of float32 values."""
    import struct

    if blob is None:
        return None
    try:
        blob = bytes(blob)
    except Exception:
        return None
    if not blob or len(blob) % 4:
        return None
    return list(struct.unpack("<%df" % (len(blob) // 4), blob))


def _row_to_db(row):
    """A store-dict row -> a tuple for the rows table, in
    ROW_COLUMNS order. The prefix is ALWAYS re-rendered from
    the row (it is derived data, never the truth — a carried
    prefix from before a field changed must not survive a
    save). The embedding columns are left for the caller (save
    keeps a still-valid stored vector, migration writes NULL)."""
    row = row or {}
    norm = _norm_row(row)
    try:
        prefix = memory_prefix.render_prefix(row)
    except Exception:
        prefix = ""
    values = []
    for col in ROW_COLUMNS:
        if col == "prefix":
            values.append(prefix)
        elif col in ("embedding", "embedding_hash"):
            values.append(None)
        elif col in ("merged_from", "access_days"):
            values.append(json.dumps(norm[col], ensure_ascii=False))
        elif col == "extras":
            values.append(json.dumps(norm["extras"], ensure_ascii=False))
        elif col == "is_hidden_topic_marker":
            values.append(1 if norm[col] else 0)
        else:
            values.append(norm[col])
    return tuple(values), prefix


def _db_to_row(values):
    """A rows-table tuple -> a store-dict row. Extra keys kept in
    the extras column are folded back in, so the dict that comes
    out carries everything the dict that went in carried."""
    row = {}
    for col, value in zip(DB_COLUMNS, values):
        if col in ("merged_from", "access_days", "extras"):
            try:
                row[col] = json.loads(value) if value else (
                    [] if col != "extras" else {})
            except (ValueError, TypeError):
                row[col] = [] if col != "extras" else {}
        elif col == "is_hidden_topic_marker":
            row[col] = bool(value)
        elif col in ("embedding", "embedding_hash"):
            continue  # derived columns, never part of the row dict
        else:
            row[col] = value
    extras = row.pop("extras", {})
    if isinstance(extras, dict):
        for key, value in extras.items():
            row.setdefault(key, value)
    return row


def _create_schema(conn):
    """Create the tables. Returns True when FTS5 is live, False
    when the index could not be built (the store still works —
    retrieval falls back to the in-process BM25-lite, and the
    fact is recorded in meta so it is said plainly)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta ("
        " key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rows ("
        " id INTEGER PRIMARY KEY,"
        " kind TEXT, text TEXT, importance INTEGER,"
        " confidence INTEGER, frequency INTEGER, status TEXT,"
        " tier TEXT, created TEXT, valid_from TEXT, valid_to TEXT,"
        " superseded_by INTEGER, merged_into INTEGER, source TEXT,"
        " topic TEXT, hidden_at TEXT, relation TEXT,"
        " identity_field TEXT, polarity TEXT,"
        " is_hidden_topic_marker INTEGER, confirmations INTEGER,"
        " merged_from TEXT, access_days TEXT, person TEXT,"
        " prefix TEXT, embedding BLOB, embedding_hash TEXT,"
        " extras TEXT)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rows_status ON rows(status)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rows_topic ON rows(topic)")
    # Stage 2 S7 — the memory graph. nodes + edges are DERIVED
    # data, like the prefix column: rebuilt from the rows (and
    # the people book) by tools/memory_graph.py, persisted here
    # so the graph survives a restart without a rebuild. A
    # persisted copy is never trusted over the rows — a caller
    # that needs the graph rebuilds it from the rows, or
    # verifies the copy first. Expired edges stay (no-fade),
    # marked expired, never deleted.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS nodes ("
        " id TEXT PRIMARY KEY, kind TEXT, label TEXT,"
        " attrs TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS edges ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT,"
        " from_node TEXT, to_node TEXT, valid_from TEXT,"
        " valid_to TEXT, status TEXT, evidence_row INTEGER)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_edges_from"
        " ON edges(from_node)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_edges_to"
        " ON edges(to_node)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_edges_status"
        " ON edges(status)")
    fts_ok = True
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS rows_fts USING fts5("
            " text, topic, prefix, content='rows',"
            " content_rowid='id', tokenize='unicode61')")
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS rows_fts_ai AFTER INSERT"
            " ON rows BEGIN INSERT INTO rows_fts(rowid, text, topic,"
            " prefix) VALUES (new.id, new.text, new.topic,"
            " new.prefix); END")
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS rows_fts_ad AFTER DELETE"
            " ON rows BEGIN INSERT INTO rows_fts(rows_fts, rowid,"
            " text, topic, prefix) VALUES ('delete', old.id,"
            " old.text, old.topic, old.prefix); END")
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS rows_fts_au AFTER UPDATE"
            " ON rows BEGIN INSERT INTO rows_fts(rows_fts, rowid,"
            " text, topic, prefix) VALUES ('delete', old.id,"
            " old.text, old.topic, old.prefix); INSERT INTO"
            " rows_fts(rowid, text, topic, prefix) VALUES (new.id,"
            " new.text, new.topic, new.prefix); END")
    except sqlite3.Error:
        fts_ok = False
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES"
                 " ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES"
                 " ('fts5', ?)", ("1" if fts_ok else "0",))
    return fts_ok


def _read_meta(conn):
    try:
        return {k: v for k, v in conn.execute(
            "SELECT key, value FROM meta")}
    except sqlite3.Error:
        return {}


def _is_db(path):
    """True when the path is an existing SQLite database file
    (SQLite header), not just a file with a .db suffix."""
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def connect(db_path):
    """A connection to a store database (created when missing).
    Callers use it read-only where they can; this module's own
    writers manage their transactions.

    isolation_level=None (autocommit): the writers issue their
    own explicit BEGIN / COMMIT / ROLLBACK. With the default
    legacy isolation, _create_schema's meta INSERT opens an
    implicit transaction and the writer's explicit BEGIN then
    fails with \"cannot start a transaction within a
    transaction\" — the migration died on exactly that.
    Autocommit makes the explicit transaction the only one.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    conn.execute("PRAGMA journal_mode=DELETE")
    return conn


def _failed_store():
    """The empty store for a database that could not be read,
    marked ``db_load_failed`` so the caller knows not to save
    it back over the database. The flag is an attribute, not a
    stored key, so it never lands in the JSON/SQLite file — and
    a plain dict without it behaves exactly as before."""
    from tools import forever_memory as fm

    failed = fm.StoreDict(fm.empty_store())
    failed.db_load_failed = True
    return failed


def load_store(db_path):
    """A SQLite store file -> the dict-shaped store every
    reader/writer path already works on. Missing or zero-byte
    file -> the empty store (SQLite itself accepts a zero-byte
    file as a fresh database). A file that cannot be read is
    moved aside (never deleted) and the empty store comes back
    marked ``db_load_failed`` — the caller must not save it
    back over the database. A busy/locked database is left in
    place and marked the same way, so the next start can try
    it again. Never raises, never loses a reply over a bad
    file."""
    from tools import forever_memory as fm
    from tools import safe_io

    path = Path(db_path)
    store = fm.empty_store()
    if not path.exists():
        return store
    if not _is_db(path):
        # A zero-byte file is a fresh database; anything else
        # with no SQLite header is unreadable, not empty.
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size == 0:
            return store
        kept = safe_io.quarantine_corrupt(path)
        print(safe_io.corrupt_note(path, kept))
        return _failed_store()
    try:
        conn = connect(path)
        try:
            meta = _read_meta(conn)
            cols = ", ".join(DB_COLUMNS)
            rows = [_db_to_row(values) for values in conn.execute(
                "SELECT %s FROM rows ORDER BY id" % cols)]
            store["rows"] = rows
            try:
                store["next_id"] = int(meta.get("next_id") or 0) or (
                    max((r.get("id", 0) for r in rows), default=0) + 1)
            except (TypeError, ValueError):
                store["next_id"] = (
                    max((r.get("id", 0) for r in rows), default=0) + 1)
            store["imported_from_memory_json"] = (
                meta.get("imported_from_memory_json") == "1")
        finally:
            conn.close()
    except sqlite3.Error as e:
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            print("The memory database %s is busy just now (%s) — "
                  "starting from an empty store, nothing was "
                  "deleted, and I will try the database again "
                  "next time." % (path, e))
            return _failed_store()
        kept = safe_io.quarantine_corrupt(path)
        print(safe_io.corrupt_note(path, kept))
        return _failed_store()
    return store


def save_store(db_path, store):
    """Write a dict-shaped store to SQLite, atomically (one
    transaction): the database ends up holding exactly the rows
    in the dict — no resurrected rows, no half-written saves.

    Stored vectors survive only when they are still valid: a
    row whose text or prefix changed since its vector was made
    gets embedding NULL (it re-embeds on the next batch pass).
    Unchanged rows keep their vectors untouched. Raises OSError
    on failure, like the JSON atomic save — the previous good
    database is left intact."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list((store or {}).get("rows", []))
    next_id = int((store or {}).get("next_id") or 1)
    try:
        conn = connect(path)
    except sqlite3.Error as e:
        raise OSError("could not open %s (%s)" % (path, e))
    try:
        _create_schema(conn)
        conn.execute("BEGIN")
        try:
            kept = {}
            try:
                for rid, emb, ehash, text, prefix in conn.execute(
                        "SELECT id, embedding, embedding_hash, text,"
                        " prefix FROM rows"):
                    kept[rid] = (emb, ehash, text or "", prefix or "")
            except sqlite3.Error:
                kept = {}
            conn.execute("DELETE FROM rows")
            placeholders = ", ".join(["?"] * len(ROW_COLUMNS))
            columns = ", ".join(ROW_COLUMNS)
            for row in rows:
                values, prefix = _row_to_db(row)
                values = list(values)
                row["prefix"] = prefix
                old = kept.get(row.get("id"))
                if old is not None:
                    old_emb, old_hash, old_text, old_prefix = old
                    text = row.get("text") or ""
                    want_hash = embedding_text_hash(prefix, text)
                    if (old_emb is not None and old_hash == want_hash
                            and old_text == text
                            and old_prefix == prefix):
                        values[ROW_COLUMNS.index("embedding")] = old_emb
                        values[ROW_COLUMNS.index("embedding_hash")] = \
                            old_hash
                conn.execute(
                    "INSERT INTO rows (%s) VALUES (%s)"
                    % (columns, placeholders), values)
            conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                         " VALUES ('next_id', ?)", (str(next_id),))
            conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                         " VALUES ('imported_from_memory_json', ?)",
                         ("1" if (store or {}).get(
                             "imported_from_memory_json") else "0",))
            try:
                conn.execute("INSERT INTO rows_fts(rows_fts)"
                             " VALUES ('rebuild')")
            except sqlite3.Error:
                pass
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
    except sqlite3.Error as e:
        raise OSError("could not save %s (%s)" % (path, e))
    finally:
        conn.close()


def db_row_ids(db_path):
    """The set of row ids in the database, or None when it cannot
    be read. Retrieval uses it as its staleness guard: when the
    in-memory ids differ from the database ids, the FTS5 leg is
    skipped and the in-process BM25-lite runs instead."""
    try:
        conn = connect(db_path)
        try:
            return {r[0] for r in conn.execute("SELECT id FROM rows")}
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def fts_search(db_path, query, top_k=20):
    """The FTS5 keyword leg: the row ids best matching the query,
    best first (bm25 order), at most top_k. Returns [] when the
    database or the index is missing, or the query has no usable
    terms — never raises."""
    terms = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower())
             if len(t) > 1]
    if not terms:
        return []
    match = " OR ".join('"%s"' % t for t in terms)
    try:
        conn = connect(db_path)
        try:
            meta = _read_meta(conn)
            if meta.get("fts5") != "1":
                return []
            return [r[0] for r in conn.execute(
                "SELECT rowid FROM rows_fts WHERE rows_fts MATCH ?"
                " ORDER BY bm25(rows_fts) LIMIT ?",
                (match, int(top_k)))]
        finally:
            conn.close()
    except sqlite3.Error:
        return []


def load_stored_vectors(db_path, row_ids=None):
    """Stored vectors for the given rows: {id: (vector, hash)}.
    Only rows that actually have a vector are returned. Never
    raises — a failure reads as no stored vectors, and the
    vector leg falls back to embedding live."""
    out = {}
    try:
        conn = connect(db_path)
        try:
            if row_ids:
                placeholders = ", ".join(["?"] * len(row_ids))
                cur = conn.execute(
                    "SELECT id, embedding, embedding_hash FROM rows"
                    " WHERE id IN (%s) AND embedding IS NOT NULL"
                    % placeholders, list(row_ids))
            else:
                cur = conn.execute(
                    "SELECT id, embedding, embedding_hash FROM rows"
                    " WHERE embedding IS NOT NULL")
            for rid, blob, ehash in cur:
                vec = _unpack_floats(blob)
                if vec is not None:
                    out[rid] = (vec, ehash or "")
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return out


def store_embedding(db_path, row_id, vec, prefix, text):
    """Write one row's vector + the hash of the text it was made
    from. Returns True when the write landed. A failure returns
    False — the row stays keyword-retrievable, it just has no
    stored vector yet."""
    if not isinstance(vec, list) or not vec:
        return False
    try:
        conn = connect(db_path)
        try:
            conn.execute(
                "UPDATE rows SET embedding = ?, embedding_hash = ?"
                " WHERE id = ?",
                (_pack_floats(vec),
                 embedding_text_hash(prefix, text), int(row_id)))
            conn.commit()
            return conn.total_changes > 0
        finally:
            conn.close()
    except (sqlite3.Error, ValueError, OverflowError):
        return False


def save_graph(db_path, graph):
    """Persist a memory graph (Stage 2 S7): the nodes + edges
    tables end up holding exactly the graph given — a whole
    rewrite in one transaction, never a merge with a stale
    copy. ``graph`` is the persistable shape
    {"nodes": [...], "edges": [...]} — callers pass
    tools/memory_graph.to_storage(graph) for a built graph.
    Returns a report dict, never raises."""
    report = {"ok": False, "nodes": 0, "edges": 0, "message": ""}
    nodes = (graph or {}).get("nodes", []) or []
    edges = (graph or {}).get("edges", []) or []
    try:
        conn = connect(db_path)
    except sqlite3.Error as e:
        report["message"] = "could not open %s (%s)" % (db_path, e)
        return report
    try:
        _create_schema(conn)
        conn.execute("BEGIN")
        try:
            conn.execute("DELETE FROM nodes")
            conn.execute("DELETE FROM edges")
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                conn.execute(
                    "INSERT INTO nodes (id, kind, label, attrs)"
                    " VALUES (?, ?, ?, ?)",
                    (node.get("id"), node.get("kind"),
                     node.get("label"),
                     json.dumps(node.get("attrs") or {},
                                ensure_ascii=False)))
            for edge in edges:
                if not isinstance(edge, dict):
                    continue
                conn.execute(
                    "INSERT INTO edges (kind, from_node, to_node,"
                    " valid_from, valid_to, status, evidence_row)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (edge.get("kind"), edge.get("from"),
                     edge.get("to"), edge.get("valid_from"),
                     edge.get("valid_to"), edge.get("status"),
                     edge.get("evidence_row")))
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
    except sqlite3.Error as e:
        report["message"] = "could not save the graph (%s)" % e
        return report
    finally:
        conn.close()
    report["ok"] = True
    report["nodes"] = len(nodes)
    report["edges"] = len(edges)
    report["message"] = ("Saved %d nodes and %d edges."
                         % (len(nodes), len(edges)))
    return report


def load_graph(db_path):
    """A persisted graph back out of the nodes + edges tables:
    {"nodes": [...], "edges": [...]}. Empty when the database
    or the tables are missing — never raises. The caller
    rebuilds the indexes (tools/memory_graph.from_storage)
    and, when it has the store, the row lookup. A persisted
    copy is a convenience, not the truth: the rows are."""
    out = {"nodes": [], "edges": []}
    try:
        conn = connect(db_path)
        try:
            meta = _read_meta(conn)
            if meta.get("schema_version") is None:
                return out
            for nid, kind, label, attrs in conn.execute(
                    "SELECT id, kind, label, attrs FROM nodes"):
                try:
                    attrs = json.loads(attrs) if attrs else {}
                except (ValueError, TypeError):
                    attrs = {}
                out["nodes"].append({"id": nid, "kind": kind,
                                     "label": label, "attrs": attrs})
            for (eid, kind, frm, to, vf, vt, status,
                 evidence) in conn.execute(
                    "SELECT id, kind, from_node, to_node,"
                    " valid_from, valid_to, status, evidence_row"
                    " FROM edges ORDER BY id"):
                out["edges"].append(
                    {"id": eid, "kind": kind, "from": frm,
                     "to": to, "valid_from": vf, "valid_to": vt,
                     "status": status, "evidence_row": evidence})
        finally:
            conn.close()
    except sqlite3.Error:
        return {"nodes": [], "edges": []}
    return out


def graph_counts(db_path):
    """(nodes, edges) in the persisted graph tables, or (0, 0)
    when they cannot be read. Never raises."""
    try:
        conn = connect(db_path)
        try:
            nodes = conn.execute(
                "SELECT COUNT(*) FROM nodes").fetchone()[0]
            edges = conn.execute(
                "SELECT COUNT(*) FROM edges").fetchone()[0]
            return int(nodes), int(edges)
        finally:
            conn.close()
    except sqlite3.Error:
        return 0, 0


def store_info(db_path):
    """Plain facts about a store database, for status/diagnostics.
    Never raises."""
    path = Path(db_path)
    info = {"exists": False, "path": str(path), "rows": 0,
            "live": 0, "fts5": False, "content_hash": None,
            "migrated_from": None, "graph_nodes": 0,
            "graph_edges": 0}
    if not path.exists() or not _is_db(path):
        return info
    info["exists"] = True
    try:
        conn = connect(path)
        try:
            meta = _read_meta(conn)
            info["fts5"] = meta.get("fts5") == "1"
            info["migrated_from"] = meta.get("migrated_from")
            counts = dict(conn.execute(
                "SELECT status, COUNT(*) FROM rows GROUP BY status"))
            info["rows"] = sum(counts.values())
            info["live"] = counts.get("live", 0)
            try:
                info["graph_nodes"] = conn.execute(
                    "SELECT COUNT(*) FROM nodes").fetchone()[0]
                info["graph_edges"] = conn.execute(
                    "SELECT COUNT(*) FROM edges").fetchone()[0]
            except sqlite3.Error:
                pass
            cols = ", ".join(DB_COLUMNS)
            rows = [_db_to_row(values) for values in conn.execute(
                "SELECT %s FROM rows ORDER BY id" % cols)]
            info["content_hash"] = store_content_hash(rows)
        finally:
            conn.close()
    except sqlite3.Error as e:
        info["error"] = str(e)
    return info


def migrate_json_to_sqlite(json_path, db_path):
    """The one-time JSON -> SQLite converter.

    Reads the JSON store, builds the database at a temp path,
    verifies it (row count + per-row content hash + whole-store
    hash, read back from the database), and only then moves it
    into place. The JSON file is never modified, never deleted —
    it stays as the rollback.

    Idempotent: running it twice changes nothing the second
    time. When the database already holds exactly this JSON
    (same source hash, same content), the second run verifies
    and reports "already migrated" without writing anything.
    When the JSON has changed since the migration, the run
    refuses — the SQLite store is live by then, and silently
    overwriting it with a stale JSON would lose memories.

    Returns a report dict, never raises:
      {"ok": bool, "rows": int, "content_hash": str|None,
       "already_migrated": bool, "fts5": bool,
       "message": str, "db": str, "json": str}
    """
    json_path = Path(json_path)
    db_path = Path(db_path)
    report = {"ok": False, "rows": 0, "content_hash": None,
              "already_migrated": False, "fts5": False,
              "message": "", "db": str(db_path),
              "json": str(json_path)}
    # Read the JSON first, and refuse a file that does not parse
    # — migrating a corrupt file as an empty store would be data
    # loss dressed up as success.
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        report["message"] = (
            "I could not read %s (%s) — nothing was migrated, the "
            "JSON store is untouched." % (json_path, e))
        return report
    if not isinstance(raw, dict) or not isinstance(
            raw.get("rows", []), list):
        report["message"] = (
            "%s is not a memory store (no rows list) — nothing was "
            "migrated, the JSON store is untouched." % json_path)
        return report
    rows = [r for r in raw.get("rows", []) if isinstance(r, dict)]
    json_bytes = json_path.read_bytes()
    source_hash = hashlib.sha256(json_bytes).hexdigest()
    content_hash = store_content_hash(rows)
    report["rows"] = len(rows)
    report["content_hash"] = content_hash

    # Already migrated? Verify, do not rewrite.
    if db_path.exists() and _is_db(db_path):
        try:
            conn = connect(db_path)
            try:
                meta = _read_meta(conn)
            finally:
                conn.close()
        except sqlite3.Error as e:
            report["message"] = (
                "The database %s could not be read (%s) — nothing "
                "was changed." % (db_path, e))
            return report
        if meta.get("migrated_from"):
            if meta.get("migrated_from") != source_hash:
                report["message"] = (
                    "The JSON store changed since this database was "
                    "migrated from it — the SQLite store is live "
                    "now, so I am not overwriting it with the old "
                    "JSON. Migrate by hand if the JSON is really "
                    "newer.")
                return report
            info = store_info(db_path)
            if info.get("content_hash") == content_hash and \
                    info.get("rows") == len(rows):
                report["ok"] = True
                report["already_migrated"] = True
                report["fts5"] = bool(info.get("fts5"))
                report["message"] = (
                    "Already migrated: %d rows, content hash "
                    "matches, nothing changed." % len(rows))
                return report
            report["message"] = (
                "The database claims this migration but its content "
                "no longer matches the JSON (%s rows in the "
                "database, %s in the JSON) — nothing was changed; "
                "look at the database before migrating again."
                % (info.get("rows"), len(rows)))
            return report
        report["message"] = (
            "%s is already a database, but not one this migration "
            "created — nothing was changed." % db_path)
        return report
    if db_path.exists():
        report["message"] = (
            "%s already exists and is not a database — nothing was "
            "changed." % db_path)
        return report

    # Build at a temp path in the same directory, verify, then
    # move into place. Any failure removes the temp file and
    # leaves the JSON untouched.
    tmp_path = db_path.with_name(db_path.name + ".tmp")
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if tmp_path.exists():
            tmp_path.unlink()
        conn = connect(tmp_path)
        try:
            fts_ok = _create_schema(conn)
            conn.execute("BEGIN")
            try:
                placeholders = ", ".join(["?"] * len(ROW_COLUMNS))
                columns = ", ".join(ROW_COLUMNS)
                for row in rows:
                    values, _prefix = _row_to_db(row)
                    conn.execute(
                        "INSERT INTO rows (%s) VALUES (%s)"
                        % (columns, placeholders), list(values))
                next_id = raw.get("next_id") or (
                    max((r.get("id", 0) for r in rows), default=0) + 1)
                conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                             " VALUES ('next_id', ?)", (str(next_id),))
                conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                             " VALUES ('imported_from_memory_json', ?)",
                             ("1" if raw.get(
                                 "imported_from_memory_json") else "0",))
                conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                             " VALUES ('migrated_from', ?)",
                             (source_hash,))
                conn.execute("INSERT OR REPLACE INTO meta(key, value)"
                             " VALUES ('content_hash', ?)",
                             (content_hash,))
                if fts_ok:
                    conn.execute("INSERT INTO rows_fts(rows_fts)"
                                 " VALUES ('rebuild')")
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
        finally:
            conn.close()
        # Verify by reading back from the temp database, not from
        # memory: count + per-row content hash + whole-store hash.
        info = store_info(tmp_path)
        if info.get("rows") != len(rows) or \
                info.get("content_hash") != content_hash:
            report["message"] = (
                "Verification failed after building the database "
                "(%s rows read back, %s expected; hash %s) — "
                "nothing was moved into place, the JSON store is "
                "untouched."
                % (info.get("rows"), len(rows),
                   "matches" if info.get("content_hash") ==
                   content_hash else "differs"))
            return report
        os.replace(tmp_path, db_path)
    except (sqlite3.Error, OSError) as e:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        report["message"] = (
            "Migration failed (%s) — nothing was moved into place, "
            "the JSON store is untouched." % e)
        return report
    report["ok"] = True
    report["fts5"] = bool(store_info(db_path).get("fts5"))
    report["message"] = (
        "Migrated %d rows to %s (count + content hash verified "
        "against the JSON). The JSON file is untouched and stays "
        "as the rollback." % (len(rows), db_path))
    return report


__all__ = [
    "migrate_json_to_sqlite", "load_store", "save_store",
    "store_info", "fts_search", "db_row_ids",
    "load_stored_vectors", "store_embedding",
    "row_content_hash", "store_content_hash",
    "embedding_text_hash", "SCHEMA_VERSION",
    "save_graph", "load_graph", "graph_counts",
]
