"""Ask-a-spreadsheet (Stage 3, also-in-stage) — ask a question about
a CSV/XLSX export, get an answer with the SQL shown.

Point Wren at a CSV or XLSX export and ask, in plain words,
"which product made the most money last month?". The 3B coder
model writes ONE SQL query; that query runs in DuckDB
(in-process, reads the CSV directly, no import step); the
answer comes back as SQL + table + chart, and exports as CSV.

Rules the code enforces, not just documents:

- DuckDB is the ONLY engine. If DuckDB is not importable the
  module refuses plainly (``duckdb_available()`` is False and
  every entry point returns an error dict) — it never silently
  substitutes another engine (no sqlite3 stand-in, ever).
- The connection is read-only in effect: only a single
  SELECT (or WITH ... SELECT) is ever run. Any query that
  writes — INSERT, UPDATE, DELETE, DROP, CREATE, ALTER,
  TRUNCATE, COPY, ATTACH, PRAGMA, CALL, or a second statement
  — is refused BEFORE it reaches DuckDB, and the refusal is
  returned as an error, never executed. The database itself is
  in-memory, so nothing persists even if a guard were missed.
- The SQL is ALWAYS shown with the answer, with the row count.
- XLSX is read by converting the first sheet to a temporary
  CSV with openpyxl and then letting DuckDB read that CSV —
  DuckDB still runs the query; openpyxl only reads the file.
- The SQL-writing step is a callable (``coder``) so tests can
  stub it: no model is ever loaded in a test. In the real app
  the coder is the 3B model; here it is just a function that
  takes (question, columns) and returns a SQL string.
- Never raises: bad input is an error dict, not a crash.
"""

import csv
import os
import re
import sys
import tempfile
from pathlib import Path

from tools import venv_pip

try:
    import duckdb
except Exception:  # pragma: no cover - missing-engine path
    duckdb = None

DUCKDB_MISSING_MSG = (
    "DuckDB is not installed on this machine, so I can't answer "
    "questions about spreadsheets yet. Install DuckDB "
    "(%s) and try again — I won't guess at the "
    "answer with a different engine."
    % venv_pip.venv_pip_command("duckdb")
)

_WRITE_WORDS = (
    # Statement keywords only — NOT function names: REPLACE()
    # is a legitimate read-only function, and a statement that
    # writes (REPLACE INTO, LOAD ...) is already caught by the
    # first-keyword check or by "into" below.
    "insert", "update", "delete", "drop", "create", "alter",
    "truncate", "copy", "attach", "detach", "pragma", "call",
    "grant", "revoke", "vacuum", "checkpoint", "install",
    "merge", "into",
)
_WRITE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:%s)(?![A-Za-z0-9_])" % "|".join(_WRITE_WORDS),
    re.IGNORECASE,
)


def duckdb_available():
    """True when the real DuckDB engine imports. Never guesses."""
    return duckdb is not None


# The last auto-install failure's plain detail (with the venv
# command), so a refused action says what actually happened
# instead of the generic missing message.
_ENSURE_ERROR = ""


def _ensure_duckdb():
    """Install DuckDB into the venv on first use (V36, Nov 18)
    and verify it really imports — the same prove-it rule as
    the voice/picture libraries: pip's exit code is not proof.
    Called only from the action entries below, never from a
    status probe. Returns True when DuckDB imports now. Never
    raises."""
    global duckdb, _ENSURE_ERROR
    if duckdb is not None:
        return True
    ok, detail = venv_pip.ensure_packages(
        sys.executable, ["duckdb"], timeout=180)
    if ok:
        try:
            import duckdb as _dd
            duckdb = _dd
            _ENSURE_ERROR = ""
            return True
        except Exception:
            pass
        _ENSURE_ERROR = ("DuckDB installed but still cannot be "
                         "imported — %s" % detail)
        return False
    _ENSURE_ERROR = detail
    return False


def _missing():
    if _ENSURE_ERROR:
        return {"ok": False, "error": _ENSURE_ERROR,
                "duckdb_available": False}
    return {"ok": False, "error": DUCKDB_MISSING_MSG,
            "duckdb_available": False}


def is_read_only_query(sql):
    """True only for a single SELECT (or WITH ... SELECT).

    Refuses anything that writes, anything with more than one
    statement, and anything that is not a query at all. The
    check is deliberately strict: a query the guard cannot
    prove read-only is refused, not run.
    """
    if not isinstance(sql, str):
        return False
    text = sql.strip()
    if not text:
        return False
    # One statement only: a semicolon anywhere but a single
    # trailing one means a second statement is hiding.
    body = text[:-1] if text.endswith(";") else text
    if ";" in body:
        return False
    # Strip -- and /* */ comments before judging the shape, so
    # a write cannot hide behind a comment.
    body = re.sub(r"--[^\n]*", " ", body)
    body = re.sub(r"/\*.*?\*/", " ", body, flags=re.S)
    first = body.strip().split(None, 1)
    if not first:
        return False
    if first[0].upper() not in ("SELECT", "WITH"):
        return False
    if _WRITE_RE.search(body):
        return False
    return True


def _sql_literal(path):
    """A file path as a safe SQL string literal."""
    return "'" + str(path).replace("'", "''") + "'"


def _table_sql(path):
    """The DuckDB table expression for a CSV/XLSX file."""
    return "read_csv_auto(%s, header=true)" % _sql_literal(path)


def _prepare_file(path):
    """Return (csv_path, tmp_path_or_None, error).

    CSV is used as-is. XLSX is converted to a temporary CSV
    with openpyxl (first sheet, first row = headers); the temp
    file is the caller's to delete.
    """
    if not path or not isinstance(path, str):
        return None, None, "no file given — point me at a CSV or XLSX export first"
    if not os.path.isfile(path):
        return None, None, "I can't find that file: %s" % path
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return path, None, None
    if ext == ".xlsx":
        try:
            import openpyxl
        except Exception:
            return None, None, (
                "openpyxl is not installed, so I can't read .xlsx "
                "files on this machine — save the export as .csv "
                "and try again")
        try:
            wb = openpyxl.load_workbook(path, read_only=True,
                                        data_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
        except Exception as exc:
            return None, None, "I couldn't read that .xlsx file: %s" % exc
        if not rows:
            return None, None, "that .xlsx file looks empty — no rows at all"
        tmp = tempfile.NamedTemporaryFile(
            suffix=".csv", delete=False, mode="w", newline="",
            encoding="utf-8")
        try:
            writer = csv.writer(tmp)
            for row in rows:
                writer.writerow([
                    "" if v is None else v for v in row])
        finally:
            tmp.close()
        return tmp.name, tmp.name, None
    return None, None, (
        "I can read .csv and .xlsx exports only — "
        "that file is %s" % (ext or "an unknown type"))


def describe_file(path):
    """Column names (and types) of a spreadsheet, or an error dict.

    Returns {"ok": True, "columns": [...], "dtypes": {...}}.
    """
    if not _ensure_duckdb():
        return _missing()
    csv_path, tmp_path, err = _prepare_file(path)
    if err:
        return {"ok": False, "error": err, "duckdb_available": True}
    try:
        con = duckdb.connect(":memory:")
        try:
            cur = con.execute(
                "SELECT * FROM %s LIMIT 0" % _table_sql(csv_path))
            columns = [d[0] for d in cur.description or []]
            dtypes = {d[0]: str(d[1]) for d in (cur.description or [])}
        finally:
            con.close()
        if not columns:
            return {"ok": False,
                    "error": "that file has no columns I can read",
                    "duckdb_available": True}
        return {"ok": True, "columns": columns, "dtypes": dtypes,
                "duckdb_available": True}
    except Exception as exc:
        return {"ok": False,
                "error": "I couldn't read that file: %s" % exc,
                "duckdb_available": True}
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def run_query(path, sql):
    """Run ONE read-only query over a spreadsheet file.

    Returns {"ok": True, "sql": sql, "columns": [...],
    "rows": [[...], ...], "row_count": n} — the SQL is always
    echoed back with the answer — or {"ok": False, "error": ...}.
    A write query is refused before DuckDB ever sees it — and
    before any install is attempted: a refused query must
    never trigger a download.
    """
    if not is_read_only_query(sql):
        return {"ok": False,
                "error": "that query isn't a plain read-only SELECT — "
                         "I only run single SELECT queries over "
                         "spreadsheets, never anything that writes",
                "sql": sql if isinstance(sql, str) else "",
                "duckdb_available": duckdb_available()}
    if not _ensure_duckdb():
        return _missing()
    csv_path, tmp_path, err = _prepare_file(path)
    if err:
        return {"ok": False, "error": err, "sql": sql,
                "duckdb_available": True}
    try:
        con = duckdb.connect(":memory:")
        try:
            # The file is the only table the query may touch:
            # expose it as `data` and run the query as written.
            con.execute(
                "CREATE VIEW data AS SELECT * FROM %s"
                % _table_sql(csv_path))
            cur = con.execute(sql)
            columns = [d[0] for d in cur.description or []]
            rows = [list(r) for r in cur.fetchall()]
        finally:
            con.close()
        return {"ok": True, "sql": sql.strip(), "columns": columns,
                "rows": rows, "row_count": len(rows),
                "duckdb_available": True}
    except Exception as exc:
        return {"ok": False,
                "error": "that query didn't run: %s" % exc,
                "sql": sql, "duckdb_available": True}
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def ask_spreadsheet(path, question, coder=None):
    """Ask a plain-words question about a spreadsheet.

    ``coder`` is a callable(question, columns) -> SQL string —
    in the real app the 3B coder model; in tests a stub. The
    spreadsheet is exposed to the query as a view named
    ``data`` (so the SQL reads ``SELECT ... FROM data ...``).
    With no coder the step refuses plainly instead of
    inventing SQL. Returns the run_query result, plus "question".
    """
    if not _ensure_duckdb():
        return _missing()
    if not question or not str(question).strip():
        return {"ok": False,
                "error": "ask me something about the spreadsheet first",
                "duckdb_available": True}
    if coder is None:
        return {"ok": False,
                "error": "the coder model isn't loaded, so I can't "
                         "turn that question into SQL yet — load the "
                         "3B coder and ask again",
                "duckdb_available": True}
    described = describe_file(path)
    if not described.get("ok"):
        return described
    try:
        sql = coder(str(question).strip(), described["columns"])
    except Exception as exc:
        return {"ok": False,
                "error": "the coder couldn't turn that into SQL: %s" % exc,
                "duckdb_available": True}
    if not isinstance(sql, str) or not sql.strip():
        return {"ok": False,
                "error": "the coder came back with no SQL — ask it "
                         "another way",
                "duckdb_available": True}
    result = run_query(path, sql)
    result["question"] = str(question).strip()
    return result


def export_csv(result, out_path):
    """Write an answer's rows to a CSV file. Returns (ok, msg)."""
    try:
        if not isinstance(result, dict) or not result.get("ok"):
            return False, "there's no answer to export — the query didn't run"
        with open(out_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(result.get("columns") or [])
            for row in result.get("rows") or []:
                writer.writerow(row)
        return True, "answer saved to %s (%d rows)" % (
            out_path, result.get("row_count", 0))
    except Exception as exc:
        return False, "I couldn't save that CSV: %s" % exc


def chart_svg(result, out_path, title="Answer"):
    """Bar chart of an answer's first two columns (label, value).

    Uses tools/charts.py — the same deterministic SVG drawing
    the rest of Wren uses. Returns (ok, msg). Needs at least
    one row whose second column is a number.
    """
    try:
        from tools import charts
    except Exception as exc:
        return False, "the chart drawer isn't available: %s" % exc
    try:
        if not isinstance(result, dict) or not result.get("ok"):
            return False, "there's no answer to chart — the query didn't run"
        rows = result.get("rows") or []
        if not rows:
            return False, "there's nothing to chart — the answer has no rows"
        points = []
        for row in rows:
            if len(row) < 2:
                continue
            try:
                value = float(row[1])
            except (TypeError, ValueError):
                continue
            points.append((str(row[0]), value))
        if not points:
            return False, (
                "I can't chart that answer — its second column "
                "isn't numbers")
        data = {"points": points, "title": title}
        ok = charts.save_svg(data, "bar", out_path)
        if not ok:
            return False, "the chart couldn't be saved"
        return True, "chart saved to %s" % out_path
    except Exception as exc:
        return False, "I couldn't draw that chart: %s" % exc


def render_answer(result):
    """Plain-text rendering: the question, the SQL, the row count
    and the table — the SQL is always shown, never hidden."""
    if not isinstance(result, dict):
        return "no answer — something went wrong before the query ran"
    if not result.get("ok"):
        return "I couldn't answer that: %s" % result.get(
            "error", "unknown error")
    lines = []
    if result.get("question"):
        lines.append("Question: %s" % result["question"])
    lines.append("SQL: %s" % result.get("sql", ""))
    lines.append("Rows: %d" % result.get("row_count", 0))
    columns = result.get("columns") or []
    if columns:
        lines.append(" | ".join(columns))
        for row in result.get("rows") or []:
            lines.append(" | ".join(str(v) for v in row))
    return "\n".join(lines)


# --- Wiring: steps engine + chat -------------------------------------
# The sweep fix (Nov 14): the module had no path in — no chat
# words, no step tool. Both doors are here now, and both use
# the same parser, so a step and a chat turn mean the same
# thing. The file is named in the words; the question is the
# rest. A bare filename resolves against the tree when it is
# not an existing file as written.

_FILE_RE = re.compile(
    r"([A-Za-z0-9_.\-/\\ ]+?\.(?:csv|xlsx))", re.IGNORECASE)
_FILLER = ("ask", "my", "the", "spreadsheet", "file", "in",
           "about", "question")
_BASE = Path(__file__).resolve().parent.parent


def parse_step(text):
    """The (file, question) in a step or a chat turn.

    Returns {"path", "question", "error"}: path is None when
    no .csv/.xlsx file is named at all (not a spreadsheet
    turn); question is None when a file is named but nothing
    is asked about it. Never raises.
    """
    try:
        raw = " ".join(str(text or "").split())
        # Leading filler words ("ask", "my", "the", ...) are
        # stripped BEFORE the file is looked for: the file
        # pattern allows spaces (a name like "sales data.csv"),
        # so without this "ask budget.csv" matches as a path
        # of "ask budget.csv".
        tokens = raw.split()
        while tokens and tokens[0].strip(",;:?.!").lower() in _FILLER:
            tokens.pop(0)
        raw = " ".join(tokens)
        m = _FILE_RE.search(raw)
        if not m:
            return {"path": None, "question": None,
                    "error": "no spreadsheet file was named — point "
                             "me at a .csv or .xlsx file and ask "
                             "about it"}
        path = m.group(1).strip()
        # A spaced match may have swallowed a verb ("check
        # budget.csv"): if the whole match is not a file but
        # the last word of it is, the last word is the file.
        if " " in path and not os.path.isfile(path):
            suffix = path.rsplit(" ", 1)[-1]
            if os.path.isfile(suffix) or (_BASE / suffix).is_file():
                path = suffix
        question = (raw[:m.start()] + " " + raw[m.end():])
        question = re.sub(r"\(tool:\s*spreadsheet\)", " ",
                          question, flags=re.IGNORECASE)
        tokens = question.split()
        while tokens:
            first = tokens[0].strip(",;:?.!")
            if not first or first.lower() in _FILLER:
                tokens.pop(0)
            else:
                break
        while tokens:
            last = tokens[-1].strip(",;:?.!")
            if not last or last.lower() in _FILLER:
                tokens.pop()
            else:
                break
        question = " ".join(tokens).strip(",;: ")
        if not question:
            return {"path": path, "question": None,
                    "error": "ask me something about that "
                             "spreadsheet first"}
        if not os.path.isabs(path) and not os.path.isfile(path):
            cand = _BASE / path
            if cand.is_file():
                path = str(cand)
        return {"path": path, "question": question, "error": None}
    except Exception:
        return {"path": None, "question": None,
                "error": "I could not read that spreadsheet question"}


def _extract_sql(text):
    """The SQL in a coder reply: strip fences and prose, keep
    the first SELECT/WITH statement (anything after a
    semicolon is dropped — the guard refuses it anyway).
    Never raises."""
    try:
        raw = re.sub(r"```sql|```", " ", str(text or ""),
                     flags=re.IGNORECASE)
        m = re.search(r"\b(SELECT|WITH)\b.*", raw,
                      flags=re.IGNORECASE | re.S)
        if not m:
            return ""
        return m.group(0).split(";")[0].strip()
    except Exception:
        return ""


def brain_coder(question, columns):
    """The production coder: the loaded brain writes ONE
    read-only SELECT over a view named ``data`` with the
    given columns. Returns the SQL string, or "" when the
    brain is blocked or unavailable — the caller refuses
    plainly, never guesses. The read-only guard in run_query
    is the real protection: a bad coder output is refused
    before DuckDB ever sees it, whatever wrote it. Never
    raises.
    """
    try:
        from tools import brain
        blocked = brain.switch_block()
        if blocked:
            return ""
        cols = ", ".join(str(c) for c in (columns or []))
        prompt = ("Write ONE read-only SQL SELECT query over a "
                  "table named data with columns %s, answering "
                  "this question: %s. Return only the SQL, "
                  "nothing else — no explanation, no markdown."
                  % (cols, question))
        g = brain.generate("chat", prompt, max_tokens=200,
                           temperature=0.0)
        if not g.get("ok"):
            return ""
        return _extract_sql(g.get("text") or "")
    except Exception:
        return ""


def handle_chat_turn(text, base=None, coder=None):
    """One spreadsheet turn in chat (CLI + GUI talk paths).
    Returns the reply string, or None when the turn names no
    spreadsheet file. A turn only counts when it ASKS
    something about the file — a question mark, "ask", or a
    question word — so "open budget.csv" is a file turn, not
    a spreadsheet question, and falls through to the brain.
    ``coder`` is the SQL writer — the loaded brain by
    default, a stub in tests. Never raises.
    """
    try:
        parsed = parse_step(text)
        if parsed.get("path") is None:
            return None
        if parsed.get("question") is None:
            # A file named but nothing asked ("open budget.csv")
            # is a file turn, not a spreadsheet question — it
            # falls through to the brain, never a guessed
            # answer. (A plan step with no question is refused
            # plainly by the steps engine instead — that door
            # uses parse_step directly.)
            return None
        low = " ".join(str(text or "").split()).lower()
        if not ("?" in low or re.search(r"\bask\b", low)
                or re.search(r"\b(which|what|how|when|where|who|"
                             r"how many|how much)\b", low)):
            return None
        result = ask_spreadsheet(
            parsed["path"], parsed["question"],
            coder=coder or brain_coder)
        return render_answer(result)
    except Exception:
        return None
