"""Tests for Stage 3 also-in-stage: Ask-a-spreadsheet
(tools/spreadsheet.py, DuckDB — the real engine, no stand-in).

The 3B coder is stubbed: no model is ever loaded in a test.
DuckDB itself IS real here — pip install duckdb succeeded in
the sandbox (2.0.0), so these tests run against the real
engine. If DuckDB is absent the module refuses plainly, and
that refusal is asserted too (not skipped).
"""

import csv
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import spreadsheet

SALES_ROWS = [
    ["product", "month", "revenue"],
    ["Loaf", "2026-10", "120.50"],
    ["Loaf", "2026-09", "90.00"],
    ["Cake", "2026-10", "310.25"],
    ["Cake", "2026-09", "200.00"],
    ["Bun", "2026-10", "45.75"],
]


@pytest.fixture()
def sales_csv(tmp_path):
    path = tmp_path / "sales.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(SALES_ROWS)
    return str(path)


def _coder_top_product(question, columns):
    assert "product" in columns and "revenue" in columns
    return ("SELECT product, SUM(revenue) AS total FROM data "
            "WHERE month = '2026-10' GROUP BY product "
            "ORDER BY total DESC LIMIT 1")


# --- the known CSV, the known question -----------------------------------

def test_ask_known_question_right_answer(sales_csv):
    result = spreadsheet.ask_spreadsheet(
        sales_csv, "which product made the most money last month?",
        coder=_coder_top_product)
    assert result["ok"], result
    assert result["row_count"] == 1
    assert result["rows"][0][0] == "Cake"
    assert abs(float(result["rows"][0][1]) - 310.25) < 0.01


def test_sql_always_shown_with_row_count(sales_csv):
    result = spreadsheet.ask_spreadsheet(
        sales_csv, "which product made the most money last month?",
        coder=_coder_top_product)
    assert result["ok"], result
    assert "SELECT product" in result["sql"]
    assert "row_count" in result and result["row_count"] == 1
    rendered = spreadsheet.render_answer(result)
    assert "SELECT product" in rendered
    assert "Rows: 1" in rendered
    assert "Cake" in rendered


def test_describe_columns(sales_csv):
    described = spreadsheet.describe_file(sales_csv)
    assert described["ok"], described
    assert described["columns"] == ["product", "month", "revenue"]


def test_export_csv_round_trip(sales_csv, tmp_path):
    result = spreadsheet.ask_spreadsheet(
        sales_csv, "which product made the most money last month?",
        coder=_coder_top_product)
    out = str(tmp_path / "answer.csv")
    ok, msg = spreadsheet.export_csv(result, out)
    assert ok, msg
    with open(out, encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["product", "total"]
    assert rows[1][0] == "Cake"


def test_chart_svg(sales_csv, tmp_path):
    result = spreadsheet.run_query(
        sales_csv,
        "SELECT product, SUM(revenue) AS total FROM data "
        "GROUP BY product ORDER BY total DESC")
    assert result["ok"], result
    out = str(tmp_path / "chart.svg")
    ok, msg = spreadsheet.chart_svg(result, out, title="Revenue")
    assert ok, msg
    assert Path(out).stat().st_size > 0
    assert "<svg" in Path(out).read_text(encoding="utf-8")


def test_xlsx_read_via_duckdb(tmp_path):
    pytest.importorskip("openpyxl")
    import openpyxl
    path = tmp_path / "sales.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in SALES_ROWS:
        ws.append(row)
    wb.save(path)
    result = spreadsheet.ask_spreadsheet(
        str(path), "which product made the most money last month?",
        coder=_coder_top_product)
    assert result["ok"], result
    assert result["rows"][0][0] == "Cake"


# --- read-only: the guard, not trust --------------------------------------

@pytest.mark.parametrize("bad_sql", [
    "DELETE FROM data",
    "DROP TABLE data",
    "INSERT INTO data VALUES ('x', '2026-10', 1)",
    "UPDATE data SET revenue = 0",
    "SELECT * FROM data; DROP TABLE data",
    "COPY data TO 'out.csv'",
    "CREATE TABLE t AS SELECT * FROM data",
    "SELECT * FROM data WHERE product = 'x'; DELETE FROM data",
    "WITH x AS (DELETE FROM data RETURNING *) SELECT * FROM x",
    "not sql at all",
    "",
    "",
])
def test_write_queries_refused(sales_csv, bad_sql):
    result = spreadsheet.run_query(sales_csv, bad_sql)
    assert not result["ok"], bad_sql
    assert "read-only" in result["error"] or "isn't a plain" in result["error"]


def test_read_only_function_still_allowed(sales_csv):
    # REPLACE() is a read-only function, not a write — the guard
    # must not refuse ordinary SQL because of a function name.
    result = spreadsheet.run_query(
        sales_csv,
        "SELECT REPLACE(product, 'a', 'A') FROM data LIMIT 1")
    assert result["ok"], result


def test_guard_is_checked_before_duckdb(sales_csv, monkeypatch):
    # Even if DuckDB would run it, the guard refuses first: prove
    # it by breaking the engine and showing the refusal is the
    # guard's, not the engine's — and no install is attempted
    # for a refused query (V36: the guard runs before _ensure).
    monkeypatch.setattr(spreadsheet, "duckdb", None)
    assert not spreadsheet.duckdb_available()
    monkeypatch.setattr(
        spreadsheet.venv_pip, "ensure_packages",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("no install on a refused query")))
    result = spreadsheet.run_query(sales_csv, "DROP TABLE data")
    assert not result["ok"]
    assert "read-only SELECT" in result["error"]


# --- missing engine / missing coder: plain refusal, asserted --------------

def test_refuses_plainly_without_duckdb(sales_csv, monkeypatch):
    # DuckDB missing AND the install fails: the refusal names
    # the venv command (V36) — never a silent carry-on, never
    # a bare "pip install".
    monkeypatch.setattr(spreadsheet, "duckdb", None)
    monkeypatch.setattr(
        spreadsheet.venv_pip, "ensure_packages",
        lambda *a, **k: (False, "Could not install duckdb — "
                               "still missing: duckdb. Try again "
                               "later with:\n  python3 -m pip "
                               "install duckdb"))
    result = spreadsheet.ask_spreadsheet(
        sales_csv, "which product made the most money?",
        coder=_coder_top_product)
    assert not result["ok"]
    assert "Could not install duckdb" in result["error"]
    assert "python3 -m pip install duckdb" in result["error"]


def test_auto_installs_duckdb_on_first_use(sales_csv, monkeypatch):
    # DuckDB missing but the install works: the question is
    # answered, not refused (V36: install on first use, verify
    # by import). The real duckdb import succeeds here — the
    # sandbox has duckdb installed; only the module global was
    # cleared to simulate a fresh machine.
    monkeypatch.setattr(spreadsheet, "duckdb", None)
    monkeypatch.setattr(
        spreadsheet.venv_pip, "ensure_packages",
        lambda *a, **k: (True, "Installed duckdb — verified by "
                              "import."))
    result = spreadsheet.ask_spreadsheet(
        sales_csv, "which product made the most money?",
        coder=_coder_top_product)
    assert result["ok"]
    assert result["row_count"] >= 1


def test_refuses_without_coder(sales_csv):
    result = spreadsheet.ask_spreadsheet(
        sales_csv, "which product made the most money?")
    assert not result["ok"]
    assert "coder" in result["error"]


def test_missing_file_is_plain_error():
    result = spreadsheet.run_query(
        "/no/such/file.csv", "SELECT * FROM data")
    assert not result["ok"]
    assert "can't find" in result["error"]


def test_unknown_extension_refused(tmp_path):
    path = tmp_path / "sales.txt"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    result = spreadsheet.run_query(str(path), "SELECT * FROM data")
    assert not result["ok"]
    assert ".csv and .xlsx" in result["error"]
