"""Repository layer for operational reads (spec §46: routes → services → repos)."""
from __future__ import annotations

import json

from app.repositories import provenance_repository
from app.repositories.pool import get_pooled_connection


def connect(database_url: str):
    return get_pooled_connection(database_url, connect_timeout=5)


def check_database(database_url: str) -> tuple[bool, str | None]:
    """Cheap connectivity probe. Returns (ok, error_message)."""
    try:
        conn = connect(database_url)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        finally:
            conn.close()
        return True, None
    except Exception as exc:  # surfaced in payload, never a stack trace
        # Sanitized: libpq's invalid-DSN text quotes the bad value, which can
        # be the database password. The raw error goes to the server log only.
        from app.config import settings
        return False, settings.sanitize_database_error(exc, database_url)


def latest_quality_report(database_url: str) -> dict | None:
    """Most recent data-quality report (spec §7, §38) or None if never run."""
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT report_id, run_id, generated_at, quarters, report
                FROM data_quality_reports
                ORDER BY report_id DESC
                LIMIT 1
            """)
            row = cur.fetchone()
            if not row:
                return None
            report_id, run_id, generated_at, quarters, report = row
            return {
                "report_id": report_id,
                "run_id": run_id,
                "generated_at": generated_at.isoformat(),
                "quarters": list(quarters),
                "report": report,
            }
    finally:
        conn.close()


def live_quality_counts(database_url: str) -> dict:
    """Measured, at-this-moment row counts (Phase 1.1/1.3).

    The stored report's ``database_counts`` is a snapshot taken when that
    ingestion run finished; it is frozen in time by design and must not be
    presented as "now". This returns the same keys as
    ``loader.database_counts`` but always against current database state.
    """
    from app.repositories import loader  # local import: avoids a cycle at module load

    conn = connect(database_url)
    try:
        return loader.database_counts(conn)
    finally:
        conn.close()


def invariant_counts(database_url: str) -> dict:
    """Measured values of the four data-truth invariants (Phase 1.3).

    Returned as raw numbers; the service decides pass/fail against expected
    values so this stays a dumb, testable data function.
    """
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            # 1. Dedup invariant: exactly one current row per case_id.
            cur.execute("""
                SELECT count(*) FROM (
                    SELECT case_id FROM cases
                    GROUP BY case_id
                    HAVING count(*) FILTER (WHERE is_current) <> 1
                ) bad
            """)
            bad_case_ids = cur.fetchone()[0]

            # 2. Orphans: every child row must find its case.
            cur.execute("""
                SELECT count(*) FROM case_drugs cd
                WHERE NOT EXISTS (SELECT 1 FROM cases c WHERE c.primaryid = cd.primaryid)
            """)
            orphan_drugs = cur.fetchone()[0]
            cur.execute("""
                SELECT count(*) FROM case_events ce
                WHERE NOT EXISTS (SELECT 1 FROM cases c WHERE c.primaryid = ce.primaryid)
            """)
            orphan_events = cur.fetchone()[0]

            # 4. Stored signal background must equal the live current-case count.
            cur.execute("""
                SELECT count(DISTINCT background_n),
                       min(background_n), max(background_n)
                FROM signal_scores WHERE period = 'all'
            """)
            bg_distinct, bg_min, bg_max = cur.fetchone()
            cur.execute("SELECT count(*) FROM cases WHERE is_current")
            current_cases = cur.fetchone()[0]
        return {
            "dedup_case_ids_without_one_current": bad_case_ids,
            "orphan_case_drugs": orphan_drugs,
            "orphan_case_events": orphan_events,
            "background_n_distinct_values": bg_distinct,
            "background_n_min": bg_min,
            "background_n_max": bg_max,
            "current_cases": current_cases,
        }
    finally:
        conn.close()


def per_quarter_case_stats(database_url: str) -> list[dict]:
    """Live per-quarter row counts + age/sex missingness, every loaded quarter."""
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT source_quarter,
                       count(*)                               AS case_rows,
                       count(*) FILTER (WHERE is_current)     AS current_versions,
                       count(*) FILTER (WHERE age_years IS NULL)  AS age_missing,
                       count(*) FILTER (WHERE sex IS NULL)        AS sex_missing
                FROM cases
                GROUP BY source_quarter
                ORDER BY source_quarter
            """)
            rows = cur.fetchall()
    finally:
        conn.close()
    return [
        {
            "quarter": q,
            "case_rows": case_rows,
            "current_versions": current,
            "age_missing": age_miss,
            "sex_missing": sex_miss,
            "age_missing_pct": round(100 * age_miss / case_rows, 1) if case_rows else 0.0,
            "sex_missing_pct": round(100 * sex_miss / case_rows, 1) if case_rows else 0.0,
        }
        for q, case_rows, current, age_miss, sex_miss in rows
    ]


def stored_stage_totals(database_url: str) -> dict:
    """Parse-stage totals summed over every stored per-run quality report.

    Returns ``{"totals": {...}, "quarters_covered": [...],
    "quarters_missing_report": [...], "rejection_reasons": {...}}``.
    Rejection reasons are summed separately so "rejected == reasons" can be
    checked as an invariant (Phase 1.3).
    """
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT r.quarters, r.report
                FROM data_quality_reports r
                JOIN ingest_runs u ON u.run_id = r.run_id
                WHERE u.status IN ('succeeded', 'running')
                ORDER BY r.generated_at
            """)
            rows = cur.fetchall()

            cur.execute("SELECT DISTINCT source_quarter FROM cases ORDER BY 1")
            loaded = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    totals: dict[str, int] = {}
    reasons: dict[str, int] = {}
    covered: set[str] = set()
    for quarters, report in rows:
        rep = report if isinstance(report, dict) else json.loads(report)
        covered.update(quarters or [])
        for key, val in (rep.get("stage_totals") or {}).items():
            if isinstance(val, int) and not isinstance(val, bool):
                totals[key] = totals.get(key, 0) + val
        for pq in rep.get("per_quarter") or []:
            for dataset in ("demo", "drug", "reac"):
                for reason, cnt in ((pq.get(dataset) or {}).get("rejection_reasons") or {}).items():
                    rkey = f"{dataset}_rejected_{reason}"
                    reasons[rkey] = reasons.get(rkey, 0) + cnt

    return {
        "totals": totals,
        "rejection_reasons": reasons,
        "quarters_covered": sorted(covered),
        "quarters_missing_report": [q for q in loaded if q not in covered],
    }


def ingest_run_provenance(database_url: str, run_id: int | None) -> dict:
    """What one run was built from (migrations/010), empty when unrecorded."""
    empty = {"archive_sha256s": {}, "code_revision": None}
    if run_id is None:
        return empty
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT archive_sha256s, code_revision FROM ingest_runs "
                "WHERE run_id = %s", (run_id,))
            row = cur.fetchone()
            if not row:
                return empty
            return {"archive_sha256s": dict(row[0] or {}),
                    "code_revision": row[1]}
    finally:
        conn.close()


def archive_provenance(database_url: str, quarters: list[str]) -> list[dict]:
    """Newest recorded archive hash per loaded quarter (see provenance_repository)."""
    conn = connect(database_url)
    try:
        return provenance_repository.archive_provenance(conn, quarters)
    finally:
        conn.close()


def last_ingest_run(database_url: str) -> dict | None:
    """Latest pipeline run for monitoring (spec §39) or None."""
    conn = connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT run_id, status, started_at, finished_at,
                       duration_seconds, quarters
                FROM ingest_runs
                ORDER BY run_id DESC
                LIMIT 1
            """)
            row = cur.fetchone()
            if not row:
                return None
            run_id, status, started, finished, duration, quarters = row
            return {
                "run_id": run_id,
                "status": status,
                "started_at": started.isoformat(),
                "finished_at": finished.isoformat() if finished else None,
                "duration_seconds": duration,
                "quarters": list(quarters),
            }
    finally:
        conn.close()
