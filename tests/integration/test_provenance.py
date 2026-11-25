"""Provenance end to end: what the figures were built from.

A run must store each FAERS archive's SHA-256 and its code revision
(migrations/010), and both must reach /data-quality and the citation block —
otherwise a reader can tell the figures have not moved, but not what they were
measured from.
"""
from __future__ import annotations

import hashlib
import json

import psycopg2

from app.api import create_app
from app.repositories.provenance_repository import archive_provenance

ARCHIVE_QUARTERS = ("2024q1", "2024q2")
DRUG = "ZZPROVDRUG"
EVENT = "ZZPROVEVENT"


def _q(url: str, sql: str, params: tuple = ()):
    conn = psycopg2.connect(url)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                return cur.fetchall()
            return None
    finally:
        conn.close()


def test_a_completed_run_outranks_a_dangling_one(test_db_url):
    """A killed run stays 'running' forever; it must not outrank what loaded."""
    quarter = "2099Q1"
    completed, dangling = "a" * 64, "b" * 64
    rows = _q(
        test_db_url,
        "INSERT INTO ingest_runs (quarters, status, archive_sha256s, code_revision) "
        "VALUES (%s, 'succeeded', %s, 'rev-completed'), "
        "       (%s, 'running',   %s, 'rev-dangling') "
        "RETURNING run_id",
        ([quarter], json.dumps({quarter: completed}),
         [quarter], json.dumps({quarter: dangling})),
    )
    run_ids = [row[0] for row in rows]
    try:
        conn = psycopg2.connect(test_db_url)
        try:
            found = archive_provenance(conn, [quarter])
        finally:
            conn.close()
    finally:
        _q(test_db_url, "DELETE FROM ingest_runs WHERE run_id = ANY(%s)", (run_ids,))

    assert found == [{"quarter": quarter, "sha256": completed,
                      "code_revision": "rev-completed", "run_id": run_ids[0]}], \
        "the newer 'running' run must not be cited over the completed one"

    # With no completed run for the quarter, the running one is still cited:
    # it is the only record there is.
    rows = _q(
        test_db_url,
        "INSERT INTO ingest_runs (quarters, status, archive_sha256s, code_revision) "
        "VALUES (%s, 'running', %s, 'rev-first') RETURNING run_id",
        ([quarter], json.dumps({quarter: dangling})),
    )
    try:
        conn = psycopg2.connect(test_db_url)
        try:
            found = archive_provenance(conn, [quarter])
        finally:
            conn.close()
    finally:
        _q(test_db_url, "DELETE FROM ingest_runs WHERE run_id = ANY(%s)",
           ([row[0] for row in rows],))
    assert found == [{"quarter": quarter, "sha256": dangling,
                      "code_revision": "rev-first", "run_id": rows[0][0]}]


def test_a_run_records_each_archive_hash_and_the_revision(
        test_db_url, tmp_path, monkeypatch):
    from scripts.run_ingestion import main

    monkeypatch.setenv("CODE_REVISION", "test-rev-1")
    (tmp_path / "archives").mkdir()
    expected = {}
    for quarter in ARCHIVE_QUARTERS:
        data = f"archive-{quarter}".encode()
        (tmp_path / "archives" / f"ASCII-{quarter}.zip").write_bytes(data)
        expected[quarter] = hashlib.sha256(data).hexdigest()

    rc = main(["--fixtures", "--raw-root", str(tmp_path),
               "--database-url", test_db_url])
    assert rc == 0

    row = _q(test_db_url, "SELECT archive_sha256s, code_revision FROM ingest_runs "
                          "ORDER BY run_id DESC LIMIT 1")[0]
    assert row[0] == expected
    assert row[1] == "test-rev-1"

    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    client = app.test_client()

    # ---- /data-quality: the audit carries the same hashes ----
    audit = client.get("/api/data-quality").get_json()["audit"]
    provenance = audit["provenance"]
    assert provenance["archives"] == [
        {"quarter": quarter,
         "sha256": expected[quarter],
         "code_revision": "test-rev-1",
         "run_id": audit["run"]["run_id"]}
        for quarter in ARCHIVE_QUARTERS
    ]
    assert provenance["missing_quarters"] == []
    assert provenance["code_revisions"] == ["test-rev-1"]

    html = client.get("/data-quality").get_data(as_text=True)
    assert expected["2024q1"] in html
    assert "test-rev-1" in html

    # ---- the citation block names the same inputs ----
    signal_id = _q(
        test_db_url,
        """INSERT INTO signal_scores
               (drug, event, period, a, b, c, d, case_count,
                prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
                chi_square, prr_screen, ror_screen, primary_suspect_mode,
                background_n)
           VALUES (%s, %s, 'all', 1, 2, 3, 4, 1,
                   2.0, 1.0, 3.0, 2.0, 1.0, 3.0, 4.0, TRUE, TRUE, FALSE, 5)
           RETURNING signal_id""",
        (DRUG, EVENT),
    )[0][0]
    try:
        page = client.get(f"/signals/{signal_id}").get_data(as_text=True)
    finally:
        _q(test_db_url, "DELETE FROM signal_scores WHERE signal_id = %s",
           (signal_id,))

    # The block lists every quarter's archive and the revision that loaded it,
    # so a reader can recompute the entry's archive-set digest from them.
    for quarter in ARCHIVE_QUARTERS:
        assert expected[quarter] in page
    assert "test-rev-1" in page
    digest = hashlib.sha256("\n".join(
        f"{quarter}:{expected[quarter]}" for quarter in ARCHIVE_QUARTERS
    ).encode("utf-8")).hexdigest()
    assert digest in page

    # The figures are read live, so the fingerprint is stored nowhere: the block
    # has to say it is only re-checkable by recomputing it from the score row.
    assert "recomputing the hash from that row" in page
    assert "Saved with this dossier" not in page
