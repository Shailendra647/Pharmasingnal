"""Phase 1 data-truth regressions (docs/ux/01-data-truth.md).

Covers the four Phase 1 defects:
  1.1  /api/data-quality served the frozen ingest-time snapshot
       (cases_current 3,201,449) instead of live counts (2,831,775);
  1.2  dashboard "pairs evaluated" must equal the signal_scores table;
  1.3  the Data Quality page read wrong keys (zeros next to
       "PIPELINE VERIFIED") — it must read the flat, computed audit schema;
  1.4  ungrouped thousands in chi-square / 2x2 grand total, clipped total
       cell, arbitrary chart ticks (0/630/1260/1909).
"""
from __future__ import annotations

import re

import psycopg2
import pytest

from app.api import create_app

DEDUP_SQL = """
    SELECT count(*) FROM (
        SELECT case_id FROM cases
        GROUP BY case_id
        HAVING count(*) FILTER (WHERE is_current) <> 1
    ) bad
"""


def _q(url: str, sql: str):
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()
    finally:
        conn.close()


@pytest.fixture()
def client(test_db_url):
    """Flask test client against the test DB with fixtures ingested."""
    from scripts.run_ingestion import main as ingest_main

    ingest_main(["--fixtures", "--database-url", test_db_url])
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


# ---------------------------------------------------------------------
# 1.1 — live counts, not the ingest-time snapshot
# ---------------------------------------------------------------------
def test_data_quality_counts_are_live_not_frozen_snapshot(client, test_db_url):
    live_current = _q(test_db_url, "SELECT count(*) FROM cases WHERE is_current")[0][0]
    data = client.get("/api/data-quality").get_json()
    assert data["database_counts"]["cases_current"] == live_current
    assert data["database_counts"]["cases"] == _q(
        test_db_url, "SELECT count(*) FROM cases")[0][0]
    # provenance: the frozen ingest-time snapshot is still exposed, separately
    assert data["database_counts_at_ingest"]["cases_current"] == 5
    # audit totals agree with the live counts it claims to measure
    assert data["audit"]["totals"]["cases_current"] == live_current


def test_dedup_invariant_holds_after_fixture_ingestion(client, test_db_url):
    """1.1: exactly one current version per case_id (the README invariant)."""
    assert _q(test_db_url, DEDUP_SQL)[0][0] == 0


# ---------------------------------------------------------------------
# 1.2 — dashboard numbers agree with the signal_scores table
# ---------------------------------------------------------------------
def test_dashboard_pairs_match_signal_scores_table(client, test_db_url):
    expected = _q(test_db_url,
                  "SELECT count(*) FROM signal_scores "
                  "WHERE period = 'all' AND NOT primary_suspect_mode")[0][0]
    # Phase 3.1 made "/" the question-first home page; this regression is about
    # the dashboard, which keeps its own URL.
    html = client.get("/dashboard", follow_redirects=True).get_data(as_text=True)
    assert "500 Internal Server Error" not in html
    if expected:                       # fixtures may not have computed signals
        assert f"{expected:,}" in html
    # 1.4: the two "drugs/events" counts are labelled differently now
    if expected:
        assert "drugs with" in html    # dashboard vocabulary is scoped


# ---------------------------------------------------------------------
# 1.3 — flat audit schema + computed badge + correct page keys
# ---------------------------------------------------------------------
def test_audit_schema_is_flat_and_measured(client, test_db_url):
    data = client.get("/api/data-quality").get_json()
    audit = data["audit"]
    for key in ("generated_at", "generated_display", "scope", "run",
                "totals", "invariants", "quarters", "notes"):
        assert key in audit, f"missing audit.{key}"
    assert audit["run"]["run_id"] is not None
    assert audit["run"]["generated_display"]

    keys = {i["key"] for i in audit["invariants"]}
    assert keys == {
        "dedup_one_current_per_case",
        "no_orphan_rows",
        "rejected_rows_accounted",
        "signal_background_matches_live_n",
    }
    # every invariant carries an auditable measured/expected pair
    for inv in audit["invariants"]:
        assert isinstance(inv["ok"], bool)
        assert "label" in inv and inv["label"]

    # measured dedup value equals a direct SQL read of the same thing
    bad = _q(test_db_url, DEDUP_SQL)[0][0]
    inv = next(i for i in audit["invariants"]
               if i["key"] == "dedup_one_current_per_case")
    assert inv["measured"] == bad
    assert inv["ok"] == (bad == 0)

    # background-N invariant compares stored signals with live current cases
    bg = next(i for i in audit["invariants"]
              if i["key"] == "signal_background_matches_live_n")
    assert bg["expected"] == _q(
        test_db_url, "SELECT count(*) FROM cases WHERE is_current")[0][0]

    # one flat row per loaded quarter, matching the database exactly
    db_quarters = [r[0] for r in _q(
        test_db_url, "SELECT DISTINCT source_quarter FROM cases ORDER BY 1")]
    assert [q["quarter"] for q in audit["quarters"]] == db_quarters
    for q in audit["quarters"]:
        assert q["case_rows"] > 0
        assert 0 <= q["age_missing_pct"] <= 100

    # live vocabulary counts, not stage_totals sums from one run
    assert audit["totals"]["distinct_drugs"] == _q(
        test_db_url,
        "SELECT count(DISTINCT drug_normalized) FROM case_drugs")[0][0]
    assert audit["totals"]["distinct_events"] == _q(
        test_db_url,
        "SELECT count(DISTINCT event_term) FROM case_events")[0][0]


def test_data_quality_page_reads_correct_keys(client):
    """1.3 regression: no zero-filled wrong keys, run number present,
    badge computed from the invariants, all quarters listed."""
    audit = client.get("/api/data-quality").get_json()["audit"]
    res = client.get("/data-quality")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "500 Internal Server Error" not in html

    # Run # was blank before (template read report.run_id, absent in the doc)
    assert re.search(r"Run #\d+", html)

    # wrong-key rows must be gone
    assert "Missing Age:" not in html
    assert "Unparseable Age:" not in html
    assert "Unknown Sex:" not in html

    # computed badge, not decorative
    failing = [i for i in audit["invariants"] if not i["ok"]]
    if failing:
        assert "CHECK FAILED" in html
        assert "PIPELINE VERIFIED" not in html
    else:
        assert "PIPELINE VERIFIED" in html

    # every loaded quarter appears in the per-quarter table
    for q in audit["quarters"]:
        assert q["quarter"] in html

    # human-readable timestamps rendered (raw ISO only on hover via title)
    assert re.search(r"\d{2} \w{3} \d{4} \d{2}:\d{2}", html)


def test_data_quality_page_renders_on_empty_database():
    from scripts.create_databases import ensure_database
    from scripts.migrate import apply_migrations
    from tests.conftest import require_database, scratch_database_url

    url = scratch_database_url("pharmasignal_test_empty")
    try:
        ensure_database(url)
        apply_migrations(url)
    except psycopg2.OperationalError as exc:
        require_database(f"PostgreSQL not available: {exc}")
    app = create_app(database_url=url)
    app.config["TESTING"] = True
    res = app.test_client().get("/data-quality")
    assert res.status_code == 200
    assert "No ingestion quality report" in res.get_data(as_text=True)


def test_audit_failure_does_not_read_provenance(client, test_db_url, monkeypatch):
    """The failure branch must not open a connection of its own.

    Provenance for the run summary is a second read; on the branch that exists
    because the database could not be read, it used to cost a fresh connect
    (up to 5 s) on top of the failure. The page's whole job there is to report
    that failure, so the summary is assembled without provenance instead.
    """
    from app.repositories import system_repository

    def provenance_must_not_be_read(*args, **kwargs):
        raise AssertionError(
            "the audit failure path opened a connection to read provenance")

    def audit_reads_fail(*args, **kwargs):
        raise psycopg2.OperationalError("connection already closed")

    # Sanity: with the audit working, the run's own provenance is read and used.
    real_provenance = system_repository.ingest_run_provenance
    calls = []

    def spy(*args, **kwargs):
        calls.append(args)
        return real_provenance(*args, **kwargs)

    monkeypatch.setattr(system_repository, "ingest_run_provenance", spy)

    healthy = client.get("/api/data-quality").get_json()["audit"]
    assert calls, "the healthy audit path must read the run's provenance"
    assert healthy["run"]["run_id"] is not None
    assert healthy["run"]["code_revision"] == _q(
        test_db_url,
        "SELECT code_revision FROM ingest_runs WHERE run_id = %s"
        % int(healthy["run"]["run_id"]),
    )[0][0]

    # Now the audit reads fail: the summary must come from the empty provenance
    # rather than from another connection attempt.
    monkeypatch.setattr(system_repository, "live_quality_counts", audit_reads_fail)
    monkeypatch.setattr(system_repository, "ingest_run_provenance",
                        provenance_must_not_be_read)

    data = client.get("/api/data-quality").get_json()
    audit = data["audit"]
    assert audit["error"].startswith("OperationalError")
    assert "could not be computed" in audit["notes"][0]
    assert audit["run"]["run_id"] is not None
    assert audit["run"]["code_revision"] is None
    assert audit["run"]["archive_sha256s"] == {}
    assert audit["provenance"] == {"archives": [], "code_revisions": [],
                                   "missing_quarters": []}

    # And the page renders the failure instead of raising.
    html = client.get("/data-quality").get_data(as_text=True)
    assert "500 Internal Server Error" not in html


# ---------------------------------------------------------------------
# 1.4 — formatting bugs
# ---------------------------------------------------------------------
def test_signal_detail_groups_chi_square_and_grand_total(client, test_db_url):
    """chi-square as 5,437.80 (not 5437.80) and the 2x2 TOTAL cell shows the
    full grouped grand total without clipping placeholders.

    Seeds its own row and removes it afterwards: the session-scoped test
    database persists between test modules, and mutating a fixture row would
    leak into tests/integration/test_signals.py.
    """
    a, b, c, d = 1_100_000, 22_000, 1_700_000, 9_000
    total = a + b + c + d
    conn = psycopg2.connect(test_db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO signal_scores
                   (drug, event, period, a, b, c, d, case_count,
                    prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
                    chi_square, background_n)
                   VALUES (%s, %s, 'all', %s, %s, %s, %s, %s,
                           6.6, 4.0, 10.9, 7.1, 4.2, 11.9, 5437.8, 2831775)
                   RETURNING signal_id""",
                ("__PHASE1_BIGNUM__", "__PHASE1_EVT__", a, b, c, d, a))
            signal_id = cur.fetchone()[0]
        conn.commit()
    finally:
        conn.close()

    try:
        html = client.get(f"/signals/{signal_id}").get_data(as_text=True)
        assert "500 Internal Server Error" not in html
        assert "5,437.80" in html or "5,437.8" in html
        assert "5437.80" not in html          # ungrouped form must be gone
        assert f"{total:,}" in html           # grand total rendered in full
    finally:
        conn = psycopg2.connect(test_db_url)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM signal_scores WHERE signal_id = %s",
                            (signal_id,))
            conn.commit()
        finally:
            conn.close()


def test_chart_axis_uses_nice_ticks():
    """1.4: no more arbitrary third-lines (0 / 630 / 1260 / 1909)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    src = (root / "app" / "static" / "js" / "app.js").read_text()
    assert "function niceTicks" in src
    assert "maxY * 0.33" not in src


def test_contingency_total_column_wide_enough():
    """1.4: the grand-total column was 100px and clipped '2,831,775'."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    css = (root / "app" / "static" / "css" / "index.css").read_text()
    grid = css.split(".contingency-grid", 1)[1].split("}", 1)[0]
    assert "100px" not in grid            # old clipped last column
    assert "grid-template-columns" in grid