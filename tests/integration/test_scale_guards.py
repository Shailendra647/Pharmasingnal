"""The guards that keep a million-pair corpus from taking a web worker down.

Measured against a synthetic 2,000,000-pair corpus (1,000,000 screened) built
from the production indexes: the unfiltered list count took 0.29 s, page 1
48 ms, page 8,000 (OFFSET 200,000) 1.8 s, a 10,000-row CSV page 0.1–1.0 s, and
`SHOW statement_timeout` was **0** — nothing bounded a pathological read. These
tests pin the bound (and the 503 it produces), not those timings.
"""
from __future__ import annotations

import psycopg2
import pytest

from app.api import create_app
from app.repositories import pool
from app.repositories import signal_repository as repo


@pytest.fixture()
def client(test_db_url):
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


def _show_timeout(conn) -> str:
    with conn.cursor() as cur:
        cur.execute("SHOW statement_timeout")
        return cur.fetchone()[0]


def test_every_web_connection_carries_a_statement_timeout(test_db_url):
    conn = pool.get_pooled_connection(test_db_url)
    try:
        assert _show_timeout(conn) == "1min"        # DB_STATEMENT_TIMEOUT_MS
    finally:
        conn.close()


def test_the_budget_cancels_a_runaway_statement(test_db_url):
    """A query that overruns is cancelled by PostgreSQL, and the connection lives."""
    conn = psycopg2.connect(test_db_url)
    try:
        pool.apply_statement_timeout(conn, 20)
        with pytest.raises(psycopg2.errors.QueryCanceled):
            with conn.cursor() as cur:
                cur.execute("SELECT pg_sleep(0.5)")
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            assert cur.fetchone()[0] == 1
    finally:
        conn.close()


def test_the_budget_on_a_list_read_is_local_to_its_transaction(test_db_url):
    """The tight list budget must not follow the connection to the next query."""
    conn = psycopg2.connect(test_db_url)
    try:
        repo.list_signals(conn, screened_only=True)
        assert _show_timeout(conn) == f"{pool.LIST_STATEMENT_TIMEOUT_MS / 1000:g}s"
        conn.rollback()
        assert _show_timeout(conn) == "0"
    finally:
        conn.close()

    conn = psycopg2.connect(test_db_url)
    try:
        repo.export_signals(conn, screened_only=True, limit=10)
        assert _show_timeout(conn) == f"{pool.LIST_STATEMENT_TIMEOUT_MS / 1000:g}s"
    finally:
        conn.close()


def _cancel_like_the_server(test_db_url):
    """A real QueryCanceled: a slow statement the server cancels by budget."""
    def boom(*_args, **_kwargs):
        conn = psycopg2.connect(test_db_url)
        try:
            pool.apply_statement_timeout(conn, 10)
            with conn.cursor() as cur:
                cur.execute("SELECT pg_sleep(0.5)")
        finally:
            conn.close()
    return boom


# ---------------------------------------------------------------------------
# Paging a million-pair list: the tail is read from the tail
# ---------------------------------------------------------------------------
class _RecordingCursor:
    def __init__(self, conn: "_RecordingConn") -> None:
        self._conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def execute(self, sql: str, params: tuple = ()) -> None:
        self._conn.statements.append(" ".join(sql.split()))
        self._conn.params.append(params)
        self._conn.pending = ([{"total": self._conn.total}]
                              if "COUNT(*) AS total" in sql else self._conn.rows)

    def fetchone(self):
        return self._conn.pending[0] if self._conn.pending else None

    def fetchall(self):
        return list(self._conn.pending)


class _RecordingConn:
    """A connection that records every statement, and answers a fixed corpus."""

    def __init__(self, total: int, rows: list[dict] | None = None) -> None:
        self.total = total
        self.rows = rows if rows is not None else []
        self.statements: list[str] = []
        self.params: list[tuple] = []
        self.pending: list[dict] = []

    def cursor(self, cursor_factory=None):
        return _RecordingCursor(self)


def test_the_last_page_of_a_million_pairs_is_read_without_an_offset():
    """The Last link must not walk the list: 25 rows, no OFFSET."""
    conn = _RecordingConn(total=1_000_000, rows=[{"signal_id": 1}])
    result = repo.list_signals(conn, screened_only=True, page=40_000, page_size=25)

    page_sql = conn.statements[-1]
    assert " OFFSET " not in page_sql
    assert conn.params[-1][-1] == 25         # exactly the rows on that page
    assert result["page"] == result["total_pages"] == 40_000
    assert result["has_prev"] and not result["has_next"]
    assert result["items"] == [{"signal_id": 1}]


def test_the_pages_just_before_the_tail_read_a_bounded_tail_window():
    conn = _RecordingConn(total=1_000_000, rows=[])
    repo.list_signals(conn, screened_only=True, page=39_990, page_size=25)
    assert " OFFSET " not in conn.statements[-1]
    assert conn.params[-1][-1] == 275        # this page and the 250 after it


def test_the_tail_read_never_reaches_further_than_its_window():
    """A page just outside the window must not materialise the list's tail."""
    window = repo.TAIL_READ_PAGES * 25
    conn = _RecordingConn(total=1_000_000, rows=[])
    last_page = 40_000

    inside = conn
    repo.list_signals(inside, screened_only=True, page=last_page - 10, page_size=25)
    assert " OFFSET " not in inside.statements[-1]
    assert inside.params[-1][-1] <= window

    conn = _RecordingConn(total=1_000_000, rows=[])
    repo.list_signals(conn, screened_only=True, page=last_page - 60, page_size=25)
    assert conn.statements[-1].endswith("LIMIT %s OFFSET %s")


def test_a_page_in_the_middle_still_uses_an_offset():
    """Unchanged, and reported as such: only the tail is cheap."""
    conn = _RecordingConn(total=1_000_000, rows=[])
    repo.list_signals(conn, screened_only=True, page=20_000, page_size=25)
    assert conn.statements[-1].endswith("LIMIT %s OFFSET %s")
    assert conn.params[-1][-2:] == (25, 499_975)


def test_a_list_read_that_times_out_answers_503(client, monkeypatch, test_db_url):
    monkeypatch.setattr(repo, "list_signals", _cancel_like_the_server(test_db_url))
    res = client.get("/signals")
    assert res.status_code == 503
    assert "Narrow the filter" in res.get_data(as_text=True)


def test_an_export_that_times_out_answers_503(client, monkeypatch, test_db_url):
    """The count is the expensive half and runs before the first byte."""
    monkeypatch.setattr(repo, "count_export_rows", _cancel_like_the_server(test_db_url))
    res = client.get("/signals.csv")
    assert res.status_code == 503
    assert "time budget" in res.get_data(as_text=True)
