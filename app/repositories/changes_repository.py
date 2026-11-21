"""Read-only queries for the quarter-over-quarter change report.

The report compares what the pipeline already stored, so nothing here reads
`cases`, `case_drugs` or `case_events`: a quarter's figures come from
`signal_quarterly` (pair co-occurrence) joined to the margin tables written at
ingest (drug cases, event cases, population), and a dossier's inputs come from
the fingerprints in `investigation_dossier_copies`. Every query is bounded.
"""
from __future__ import annotations

from typing import Any

from psycopg2.extras import RealDictCursor

from app.repositories.pool import get_pooled_connection


def connect(database_url: str):
    return get_pooled_connection(database_url, connect_timeout=10)


def loaded_quarters(conn) -> list[str]:
    """Quarter-ascending list of loaded quarters, from the ingest margins.

    `quarter_population` is rebuilt from the current cases at ingest, so it is
    the authoritative quarter list and its rows hold the population each
    per-quarter PRR needs.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT quarter FROM quarter_population ORDER BY quarter ASC")
        return [row[0] for row in cur.fetchall()]


def latest_refresh(conn) -> dict[str, Any] | None:
    """The most recently created refresh job, for the report's context line."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT job_id, quarter, status, started_at, finished_at, error
            FROM refresh_jobs
            ORDER BY created_at DESC, job_id DESC
            LIMIT 1
            """
        )
        row = cur.fetchone()
    return dict(row) if isinstance(row, dict) else None


def candidate_pairs(conn, *, previous: str, latest: str, min_cases: int,
                    limit: int) -> list[dict[str, Any]]:
    """Pairs with at least the case floor in either compared quarter.

    Deepest latest-quarter evidence first, so the bounded set the report
    examines is the one a reader would open first. The pooled row supplies the
    signal page link and the PRR the verdict checks compare against.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH q AS (
                SELECT drug, event,
                       COALESCE(MAX(a) FILTER (WHERE quarter = %s), 0) AS a_previous,
                       COALESCE(MAX(a) FILTER (WHERE quarter = %s), 0) AS a_latest
                FROM signal_quarterly
                WHERE NOT primary_suspect_mode AND quarter IN (%s, %s)
                GROUP BY 1, 2
                HAVING COALESCE(MAX(a) FILTER (WHERE quarter IN (%s, %s)), 0) >= %s
            )
            SELECT ss.signal_id, q.drug, q.event, ss.prr, ss.prr_screen,
                   q.a_previous, q.a_latest
            FROM q
            JOIN signal_scores ss
              ON ss.drug = q.drug AND ss.event = q.event
             AND ss.period = 'all' AND NOT ss.primary_suspect_mode
            ORDER BY q.a_latest DESC, q.a_previous DESC, q.drug, q.event
            LIMIT %s
            """,
            (previous, latest, previous, latest, previous, latest,
             max(1, int(min_cases)), max(1, int(limit))),
        )
        return [dict(row) for row in cur.fetchall()]


def pair_histories(conn, pairs: list[dict[str, Any]],
                   quarters: list[str]) -> dict[tuple[str, str], dict[str, dict[str, Any]]]:
    """Per-quarter a / drug cases / event cases / population for these pairs.

    Zero-filling happens in the caller: a pair with no row in a quarter simply
    has no entry here, which is an honest zero co-occurrence, not missing data.
    Only the requested pairs are kept, so the drug/event arrays used to keep the
    join indexed cannot widen the result.
    """
    if not pairs or not quarters:
        return {}
    drugs = sorted({row["drug"] for row in pairs})
    events = sorted({row["event"] for row in pairs})
    wanted = {(row["drug"], row["event"]) for row in pairs}
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT sq.drug, sq.event, sq.quarter, sq.a,
                   d.n AS drug_cases, e.n AS event_cases, qp.n AS population_cases
            FROM signal_quarterly sq
            JOIN quarter_population qp ON qp.quarter = sq.quarter
            LEFT JOIN drug_quarter_counts d
                   ON d.drug = sq.drug AND d.quarter = sq.quarter
            LEFT JOIN event_quarter_counts e
                   ON e.event = sq.event AND e.quarter = sq.quarter
            WHERE NOT sq.primary_suspect_mode
              AND sq.quarter = ANY(%s)
              AND sq.drug = ANY(%s) AND sq.event = ANY(%s)
            """,
            (list(quarters), drugs, events),
        )
        history: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        for row in cur.fetchall():
            key = (row["drug"], row["event"])
            if key not in wanted:
                continue
            history.setdefault(key, {})[row["quarter"]] = dict(row)
    return history


def dossier_changes(conn, limit: int) -> list[dict[str, Any]]:
    """Pairs whose two newest dossier copies differ in their input fingerprints.

    A copy's identity is its inputs: `corpus_revision` hashes the drug's label
    chunks and recorded product name, `figures_fingerprint` hashes the stored
    2x2 and every derived statistic. Two consecutive copies that disagree on
    either are exactly a pair whose label corpus or whose figures changed since
    the last check. Comparing fingerprints never needs the report text.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH ranked AS (
                SELECT id, drug, event, mode, investigation_type, status,
                       corpus_revision, figures_fingerprint, computed_at,
                       row_number() OVER (
                           PARTITION BY drug, event, mode, investigation_type
                           ORDER BY computed_at DESC, id DESC
                       ) AS rn,
                       count(*) OVER (
                           PARTITION BY drug, event, mode, investigation_type
                       ) AS copies
                FROM investigation_dossier_copies
            )
            SELECT n.drug, n.event, n.mode, n.investigation_type, n.id,
                   n.status, n.computed_at, n.copies,
                   n.corpus_revision AS latest_corpus_revision,
                   p.corpus_revision AS previous_corpus_revision,
                   n.figures_fingerprint AS latest_figures,
                   p.figures_fingerprint AS previous_figures,
                   p.id AS previous_id, p.computed_at AS previous_computed_at
            FROM ranked n
            JOIN ranked p
              ON p.drug = n.drug AND p.event = n.event AND p.mode = n.mode
             AND p.investigation_type = n.investigation_type AND p.rn = 2
            WHERE n.rn = 1
              AND (n.corpus_revision <> p.corpus_revision
                   OR n.figures_fingerprint <> p.figures_fingerprint)
            ORDER BY n.computed_at DESC, n.id DESC
            LIMIT %s
            """,
            (max(1, int(limit)),),
        )
        return [dict(row) for row in cur.fetchall()]
