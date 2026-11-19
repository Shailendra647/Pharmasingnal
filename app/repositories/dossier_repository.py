"""Stored investigation dossiers: one immutable, addressable copy per answer.

The workflow (app/agents/investigation.py) is a deterministic function of two
stored inputs — the pair's row in `signal_scores` and the drug's chunks in
`doc_chunks` — so its output can be computed once, kept, and served to every
later reader of the signal page.

There is one table and it is history, not a cache. Each row is an immutable
copy of one answer, addressed by its id (`/dossiers/<id>`), and its identity is
its content: the key, the two input revisions and a hash of the report.

    corpus_revision      md5 over the drug's label chunks: chunk id, document
                         date and a hash of the chunk text, in chunk_id order,
                         plus the product name recorded at ingest
    figures_fingerprint  sha256 over the stored 2x2 and every statistic the
                         engine derived from it (FINGERPRINT_COLUMNS)
    report_sha256        sha256 of the report exactly as stored

The newest copy for a key is the current answer. A read compares both input
revisions against the live database and treats a mismatch as a miss, so nothing
has to delete rows when a label is re-ingested or a score is recomputed: the
next write adds a new copy, and until then the old one reads as stale. Because
copies are never updated, a link keeps showing the figures and the wording that
were verified, even after the pair is recomputed.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from psycopg2.extras import Json, RealDictCursor

from app.repositories.loader import transaction

# Everything the stored row and the engine's derived figures consist of. The
# claim verifier and the arithmetic gate both read these columns, so a change
# to any of them must invalidate a stored dossier: this list is the definition
# of "the figures did not change".
FINGERPRINT_COLUMNS = (
    "a", "b", "c", "d",
    "case_count",
    "prr", "prr_lower", "prr_upper",
    "ror", "ror_lower", "ror_upper",
    "chi_square",
    "background_n", "drug_case_count", "event_case_count",
    "prr_screen", "ror_screen",
    "quarters_observed", "quarters_screening",
)

_SIGNAL_COLUMNS_SQL = ", ".join(FINGERPRINT_COLUMNS)


def normalize_mode(mode: Any) -> str:
    """Fold every spelling of the screening mode to its stored key."""
    value = str(mode or "").strip().lower()
    return "primary_suspect" if value in ("primary_suspect", "primary-suspect", "ps") else "all"


def normalize_investigation_type(investigation_type: Any) -> str:
    """Fold the dossier type to its stored key.

    Anything unrecognised is comprehensive: that is what the workflow already
    does (only "numeric_only" turns label evidence off), so the key follows the
    behaviour rather than inventing a third kind.
    """
    value = str(investigation_type or "").strip().lower()
    return "numeric_only" if value in ("numeric_only", "numeric-only", "numeric") else "comprehensive"


def figures_fingerprint(signal_row: dict[str, Any] | None) -> str:
    """Stable hash of the figures a dossier is computed from.

    Uses ``repr`` of each stored value so a float that round-trips keeps its
    exact digits and None stays distinct from 0. An absent row has no
    fingerprint, which can never equal a stored one.
    """
    if not signal_row:
        return ""
    payload = "|".join(f"{name}={signal_row.get(name)!r}" for name in FINGERPRINT_COLUMNS)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def signal_row(conn, drug: str, event: str, mode: str = "all") -> dict[str, Any] | None:
    """The pair's stored score row for this mode, or None.

    Rows come back as plain dicts so `figures_fingerprint` can be shared with
    callers that already hold one (the workflow does not, the sweep does).
    """
    primary_suspect = normalize_mode(mode) == "primary_suspect"
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT signal_id, {_SIGNAL_COLUMNS_SQL}
            FROM signal_scores
            WHERE drug = %s AND event = %s AND period = 'all'
              AND primary_suspect_mode = %s
            LIMIT 1;
            """,
            (drug.strip().upper(), event.strip().upper(), primary_suspect),
        )
        row = cur.fetchone()
    return dict(row) if isinstance(row, dict) else None


def corpus_revision(conn, drug: str) -> str:
    """md5 over the drug's stored label chunks and its recorded product name.

    The chunk *text* is hashed per row, so re-ingesting a label whose chunk ids
    and dates are unchanged but whose wording changed still moves the revision.

    The product name is part of the same hash because it is an input to
    verification, not just metadata: the citation gate accepts a quote that
    names the label's product (app/rag/dailymed_client.py: brand_names_for), so
    a re-ingest that resolves to a different product name can change a verdict
    without touching a single chunk.
    """
    drug_clean = drug.strip().upper()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT md5(
                COALESCE(md5(string_agg(
                    chunk_id || ':' || COALESCE(document_date, '') || ':' || md5(text),
                    '|' ORDER BY chunk_id)), md5(''))
                || '|product:'
                || COALESCE((SELECT product_name FROM label_products
                             WHERE drug = %s), '')
            )
            FROM doc_chunks
            WHERE drug = %s;
            """,
            (drug_clean, drug_clean),
        )
        row = cur.fetchone()
    return row[0] if row else ""


def report_sha256(report: dict[str, Any]) -> str:
    """Hash of the report exactly as it is stored.

    Canonical JSON (sorted keys, no whitespace) so the same report always hashes
    the same, whatever order the workflow built its dict in. The hash is part of
    a copy's identity: a re-run that produces different wording is a different
    dossier and gets its own permalink, instead of silently overwriting the one
    somebody already shared.
    """
    payload = json.dumps(report, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def figures_snapshot(signal_row: dict[str, Any] | None) -> dict[str, Any]:
    """The figures a dossier is computed from, as plain JSON-ready values.

    Stored beside the report so the permalink can print the 2x2 and every
    derived number it was checked against, without reading today's row (which
    may already hold different figures).
    """
    row = signal_row or {}
    return {name: row.get(name) for name in FINGERPRINT_COLUMNS}


def store_copy(
    conn,
    *,
    drug: str,
    event: str,
    mode: str,
    investigation_type: str,
    corpus_revision: str,
    figures_fingerprint: str,
    signal_id: int | None,
    status: str,
    figures: dict[str, Any],
    report: dict[str, Any],
) -> int | None:
    """Keep an immutable copy of `report` and return its permalink id.

    Idempotent by content: the same key, inputs and report resolve to the same
    row, so a pair that is recomputed without its inputs changing keeps one
    permalink rather than accumulating duplicates. Nothing is ever updated.
    """
    key = (
        drug.strip().upper(), event.strip().upper(),
        normalize_mode(mode), normalize_investigation_type(investigation_type),
        corpus_revision, figures_fingerprint, report_sha256(report),
    )
    with transaction(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO investigation_dossier_copies (
                    drug, event, mode, investigation_type, corpus_revision,
                    figures_fingerprint, report_sha256, signal_id, status,
                    figures, report
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT ON CONSTRAINT uq_investigation_dossier_copies_key
                DO NOTHING
                RETURNING id;
                """,
                (*key, signal_id, status, Json(figures), Json(report)),
            )
            row = cur.fetchone()
            if row:
                return int(row[0])
            cur.execute(
                """
                SELECT id FROM investigation_dossier_copies
                WHERE drug = %s AND event = %s AND mode = %s
                  AND investigation_type = %s AND corpus_revision = %s
                  AND figures_fingerprint = %s AND report_sha256 = %s
                LIMIT 1;
                """,
                key,
            )
            row = cur.fetchone()
    return int(row[0]) if row else None


def latest_copy(conn, drug: str, event: str, mode: str,
                investigation_type: str) -> dict[str, Any] | None:
    """The newest stored copy for this key, or None.

    Validation against the live inputs is the caller's job (it needs the two
    live fingerprints); this only reads the row.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, corpus_revision, figures_fingerprint, signal_id,
                   status, report, computed_at
            FROM investigation_dossier_copies
            WHERE drug = %s AND event = %s AND mode = %s
              AND investigation_type = %s
            ORDER BY computed_at DESC, id DESC
            LIMIT 1;
            """,
            (drug.strip().upper(), event.strip().upper(),
             normalize_mode(mode), normalize_investigation_type(investigation_type)),
        )
        row = cur.fetchone()
    if not isinstance(row, dict) or not isinstance(row.get("report"), dict):
        return None
    return dict(row)


def load_copy(conn, copy_id: int) -> dict[str, Any] | None:
    """One persisted copy by its permalink id, or None."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, drug, event, mode, investigation_type, corpus_revision,
                   figures_fingerprint, report_sha256, signal_id, status,
                   figures, report, computed_at
            FROM investigation_dossier_copies
            WHERE id = %s;
            """,
            (int(copy_id),),
        )
        row = cur.fetchone()
    if not isinstance(row, dict) or not isinstance(row.get("report"), dict):
        return None
    return dict(row)


def select_pairs(
    conn,
    *,
    modes: Iterable[str] = ("all",),
    limit: int = 200,
    drug: str | None = None,
) -> list[dict[str, Any]]:
    """The screened pairs worth precomputing, deepest evidence first.

    Screened pairs are the ones a reader is steered to (the signal list opens
    on them), so a bounded sweep spends its budget there. An unscreened pair
    is still served: the first request for it computes and stores the answer.
    """
    flags = sorted({normalize_mode(m) == "primary_suspect" for m in modes})
    drug_filter = drug.strip().upper() if drug else None
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT drug, event, primary_suspect_mode
            FROM signal_scores
            WHERE period = 'all'
              AND primary_suspect_mode = ANY(%s)
              AND prr_screen
              AND (%s::text IS NULL OR drug = %s)
            ORDER BY a DESC, chi_square DESC NULLS LAST, drug, event
            LIMIT %s;
            """,
            (flags, drug_filter, drug_filter, max(1, int(limit))),
        )
        rows = cur.fetchall()
    pairs: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            return []
        pairs.append({
            "drug": row["drug"],
            "event": row["event"],
            "mode": "primary_suspect" if row["primary_suspect_mode"] else "all",
        })
    return pairs
