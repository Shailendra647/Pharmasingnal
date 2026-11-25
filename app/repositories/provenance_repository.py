"""Reads for what the loaded corpus was built from (migrations/010).

Shared by the data-quality audit (whole corpus) and the citation block (the
quarters a page names), so both quote the same rows.
"""
from __future__ import annotations

from typing import Any, Iterable


def archive_provenance(conn,
                       quarters: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """Latest recorded archive hash per quarter, from a completed run if there is one.

    Only runs that recorded a hash for the quarter are considered: a later run
    fed from an already-extracted directory does not erase what an earlier run
    proved about the archive. Returns [] when nothing was ever recorded.

    A run writes its hashes when it starts, so a run that is still loading (or
    was killed and left `status = 'running'` for good) also has them. Ordering
    a succeeded run ahead of a running one means the quarter is cited from the
    load that finished, which is what the figures on the page came from; a
    running run is only used when no completed one recorded the quarter, i.e.
    during a corpus's first load.
    """
    sql = [
        "SELECT DISTINCT ON (q)",
        "       q                     AS quarter,",
        "       r.archive_sha256s->>q AS sha256,",
        "       r.code_revision       AS code_revision,",
        "       r.run_id              AS run_id",
        "  FROM ingest_runs r",
        "  CROSS JOIN LATERAL unnest(r.quarters) AS q",
        " WHERE r.archive_sha256s ? q",
        "   AND r.status IN ('succeeded', 'running')",
    ]
    params: list[Any] = []
    if quarters is not None:
        sql.append("   AND q = ANY(%s)")
        params.append(list(quarters))
    sql.append(" ORDER BY q, (r.status = 'succeeded') DESC, r.run_id DESC")

    with conn.cursor() as cur:
        cur.execute("\n".join(sql), params)
        rows = cur.fetchall()
    return [
        {"quarter": q, "sha256": sha, "code_revision": revision, "run_id": run_id}
        for q, sha, revision, run_id in rows
    ]
