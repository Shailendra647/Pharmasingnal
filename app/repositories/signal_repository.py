"""Signal repository (spec §14–17, §46: repositories layer).

Handles database access for signal discovery, disproportionality metrics,
drug/event profiles, and dashboard statistics.
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterator
from typing import Any

from psycopg2.extras import RealDictCursor

from app.faers.columns import SERIOUS_OUTCOME_CODES
from app.repositories.pool import (
    LIST_STATEMENT_TIMEOUT_MS,
    SEARCH_STATEMENT_TIMEOUT_MS,
    apply_statement_timeout,
    get_pooled_connection,
)


def connect(database_url: str):
    return get_pooled_connection(database_url, connect_timeout=10)


SIGNAL_SORTS = {
    "a": "a",
    "case_count": "a",
    "prr": "COALESCE(prr, 0)",
    "ror": "COALESCE(ror, 0)",
    "chi_square": "COALESCE(chi_square, 0)",
    "drug": "drug",
    "event": "event",
    "serious_outcome_share": "COALESCE(serious_outcome_share, 0)",
}

# Column order of the CSV export; the page and the file share one definition.
EXPORT_COLUMNS = [
    "signal_id", "drug", "event", "period", "mode", "a", "b", "c", "d",
    "prr", "prr_lower", "prr_upper", "ror", "ror_lower", "ror_upper",
    "chi_square", "prr_screen", "ror_screen", "background_n",
    "quarters_observed", "quarters_screening", "serious_outcome_share",
]


def _signal_where(*, drug: str | None = None, event: str | None = None,
                  mode: str = "all", screened_only: bool = False,
                  prr_screen: bool | None = None,
                  ror_screen: bool | None = None,
                  min_cases: int = 3) -> tuple[str, list[Any]]:
    """One place for the list's filter semantics, shared by page and export."""
    primary_suspect = (mode == "primary_suspect")
    where_clauses = [
        "period = 'all'",
        "primary_suspect_mode = %s",
        "a >= %s",
    ]
    params: list[Any] = [primary_suspect, max(1, int(min_cases))]

    if drug:
        drug_clean = drug.strip().upper()
        if "%" in drug_clean:
            where_clauses.append("drug LIKE %s")
            params.append(drug_clean)
        else:
            where_clauses.append("drug ILIKE %s")
            params.append(f"%{drug_clean}%")

    if event:
        event_clean = event.strip().upper()
        if "%" in event_clean:
            where_clauses.append("event LIKE %s")
            params.append(event_clean)
        else:
            where_clauses.append("event ILIKE %s")
            params.append(f"%{event_clean}%")

    if screened_only:
        where_clauses.append("(prr_screen OR ror_screen)")
    else:
        if prr_screen is not None:
            where_clauses.append("prr_screen = %s")
            params.append(bool(prr_screen))
        if ror_screen is not None:
            where_clauses.append("ror_screen = %s")
            params.append(bool(ror_screen))

    return " AND ".join(where_clauses), params


# Columns one list page reads. One definition, so the forward query and the
# tail-first query below cannot drift apart.
_LIST_COLUMNS = """
        signal_id, drug, event, period, a, b, c, d, case_count,
        prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
        chi_square, prr_screen, ror_screen, insufficient,
        continuity_corrected, background_n, drug_case_count,
        event_case_count, quarters_observed, quarters_screening,
        primary_suspect_mode, serious_outcome_share
"""


# How far back from the end of the list the tail-first read reaches, in pages.
# Reading the last page of a million-pair list costs 25 rows this way instead
# of a 1,000,000-row OFFSET, and Previous from there stays cheap for the pages
# inside the window. Past it a page is read with an OFFSET as it always was:
# bounding the window is what keeps a middle page from materialising half the
# list to turn it around.
TAIL_READ_PAGES = 40


# Sorts a key can help: `a` and `case_count` both order by the `a` column, so
# the rows before the page can be left out of the sort instead of sorted and
# discarded. The expression sorts (COALESCE(prr, 0) and friends) have nothing
# to leave out — the whole matched set is sorted either way, measured at 0.65 s
# keyed against 0.62 s with the OFFSET — so no key is offered for them.
CURSOR_SORTS = frozenset({"a", "case_count"})


def _list_page_query(where_sql: str, order_sql: str, *,
                     limit: int, offset: int | None = None
                     ) -> tuple[str, list[Any]]:
    """One page of signal_scores in the given order."""
    sql = (f"SELECT {_LIST_COLUMNS} FROM signal_scores WHERE {where_sql} "
           f"ORDER BY {order_sql} LIMIT %s")
    params: list[Any] = [limit]
    if offset is not None:
        sql += " OFFSET %s"
        params.append(offset)
    return sql, params


def list_signals(
    conn,
    *,
    drug: str | None = None,
    event: str | None = None,
    mode: str = "all",
    screened_only: bool = False,
    prr_screen: bool | None = None,
    ror_screen: bool | None = None,
    min_cases: int = 3,
    sort_by: str = "a",
    order: str = "desc",
    page: int = 1,
    page_size: int = 25,
    total: int | None = None,
    after: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Search and paginate disproportionality signals from signal_scores.

    A page is located by its number. Two reads make that cheap at the edges:
    the last pages are read from the end of the ordering (25 rows sorted, no
    OFFSET), and a Next step that carries `after = (a, signal_id)` sorts from
    that key, so a middle page costs the rows from here rather than the list
    before it. Pages without a key are read with an OFFSET under the statement
    budget. A page past the end is the last page, never an empty table.

    The count is the part that scans whatever the filter matches. A caller that
    already has the total for these filters (the service caches it) passes it
    as `total` and it is not counted again here; sorting and paging do not
    change that count.
    """
    # The count and the page both scan whatever the filter matches, and an
    # OFFSET in the middle of the list still costs what it costs; a fixed
    # budget turns a pathological filter into a fast 503, not a pinned worker.
    apply_statement_timeout(conn, LIST_STATEMENT_TIMEOUT_MS)
    where_sql, params = _signal_where(
        drug=drug, event=event, mode=mode, screened_only=screened_only,
        prr_screen=prr_screen, ror_screen=ror_screen, min_cases=min_cases,
    )

    col = SIGNAL_SORTS.get(sort_by.lower(), "a")
    dir_sql = "ASC" if order.lower() == "asc" else "DESC"
    rev_sql = "ASC" if dir_sql == "DESC" else "DESC"
    # NULLS are pinned so the two directions are exact inverses of each other
    # (PostgreSQL's default puts NULLs first for DESC and last for ASC). Every
    # sorted column is NOT NULL or wrapped in COALESCE, so this changes no
    # ordering — it makes reading the tail and reading from the start agree.
    order_sql = f"{col} {dir_sql} NULLS LAST, signal_id {dir_sql}"
    reverse_order_sql = f"{col} {rev_sql} NULLS FIRST, signal_id {rev_sql}"

    page = max(1, int(page))
    page_size = max(1, min(100, int(page_size)))
    requested_page = page    # before the clamp below: a page past the end reads
                             # the last page, so it must not use a key

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Total count for pagination
        if total is None:
            cur.execute(f"SELECT COUNT(*) AS total FROM signal_scores WHERE {where_sql}", tuple(params))
            total = cur.fetchone()["total"]
        total_pages = math.ceil(total / page_size) if total > 0 else 1
        # The page number is clamped before the rows are read, so the last page
        # is also the answer to ?page=999999.
        page = min(page, total_pages)
        offset = (page - 1) * page_size
        remaining = max(0, total - offset)          # rows from here to the end
        page_rows = min(page_size, remaining)

        rows: list[Any] = []
        if (after is not None and col == "a"
                and requested_page <= total_pages):
            # A Next step: the sort starts after the last row of the page it
            # came from, so a middle page sorts this page's worth of rows
            # instead of everything before it (measured on the 993,334-row
            # screened view: the whole read of page 20,001 went 1.76 s ->
            # 0.82 s). It is a cheaper sort, not a seek — the screened filter
            # has no index that provides this order, so both reads scan the
            # table. A key the corpus has moved past reads nothing here and
            # falls through to the page number below, so the page is never
            # blank.
            comparison = "<" if dir_sql == "DESC" else ">"
            sql, page_params = _list_page_query(
                f"{where_sql} AND (a, signal_id) {comparison} (%s, %s)",
                order_sql, limit=page_size)
            cur.execute(sql, tuple(params + [after[0], after[1]] + page_params))
            rows = cur.fetchall()

        if not rows:
            if total and remaining <= page_size * TAIL_READ_PAGES:
                # Inside the tail window: take the rows from the end backwards
                # and turn them around. Cost is `remaining` rows read and
                # sorted, not `offset` — 25 for the last page of any size of
                # list, and never more than the window, however far the reader
                # has paged.
                sql, tail_params = _list_page_query(
                    where_sql, reverse_order_sql, limit=remaining)
                cur.execute(sql, tuple(params + tail_params))
                rows = list(reversed(cur.fetchall()))[:page_rows]
            else:
                sql, page_params = _list_page_query(
                    where_sql, order_sql, limit=page_size, offset=offset)
                cur.execute(sql, tuple(params + page_params))
                rows = cur.fetchall()
        items = [dict(row) for row in rows]

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_prev": page > 1,
    }


# Rows pulled from the server per round trip by the streaming export. Small
# enough that a download of the 10,000-row cap never holds the file in memory
# (a 2 M-pair corpus measured ~37 MB peak when all rows were materialised).
EXPORT_BATCH_SIZE = 500


def _export_select(**filters: Any) -> tuple[str, list[Any]]:
    """The export's SELECT and the parameters its filters bind.

    One definition for the list-returning and streaming callers, so the file
    the page downloads and the rows a streamer sees cannot drift apart.
    """
    where_sql, params = _signal_where(
        drug=filters.get("drug"), event=filters.get("event"),
        mode=filters.get("mode", "all"),
        screened_only=filters.get("screened_only", False),
        prr_screen=filters.get("prr_screen"), ror_screen=filters.get("ror_screen"),
        min_cases=filters.get("min_cases", 3),
    )
    column = SIGNAL_SORTS.get(str(filters.get("sort_by", "a")).lower(), "a")
    direction = "ASC" if str(filters.get("order", "desc")).lower() == "asc" else "DESC"
    return (
        f"""
        SELECT signal_id, drug, event, period,
               CASE WHEN primary_suspect_mode THEN 'primary_suspect' ELSE 'all' END AS mode,
               a, b, c, d, prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
               chi_square, prr_screen, ror_screen, background_n,
               quarters_observed, quarters_screening,
               serious_outcome_share
        FROM signal_scores
        WHERE {where_sql}
        ORDER BY {column} {direction}, signal_id {direction}
        """,
        params,
    )


def count_export_rows(conn, **filters: Any) -> int:
    """How many pairs the export's filter matches, before the cap.

    Applies the list budget to the caller's transaction, so the count and the
    batched rows that follow on the same connection share one bound.
    """
    apply_statement_timeout(conn, LIST_STATEMENT_TIMEOUT_MS)
    where_sql, params = _signal_where(
        drug=filters.get("drug"), event=filters.get("event"),
        mode=filters.get("mode", "all"),
        screened_only=filters.get("screened_only", False),
        prr_screen=filters.get("prr_screen"), ror_screen=filters.get("ror_screen"),
        min_cases=filters.get("min_cases", 3),
    )
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM signal_scores WHERE {where_sql}",
                    tuple(params))
        return cur.fetchone()["total"]


def iter_export_rows(conn, *, limit: int = 10000,
                     batch_size: int = EXPORT_BATCH_SIZE,
                     **filters: Any) -> Iterator[list[dict[str, Any]]]:
    """Yield the capped export in batches, holding one batch at a time.

    A server-side (named) cursor keeps the ordered result on the PostgreSQL
    side, so the process memory an export needs is a batch, not the cap. The
    cursor lives in the caller's transaction, which is also where the time
    budget applies.
    """
    sql, params = _export_select(**filters)
    batch = max(1, int(batch_size))
    cur = conn.cursor(name="signals_export", cursor_factory=RealDictCursor)
    try:
        cur.itersize = batch
        cur.execute(sql + "LIMIT %s", tuple(params + [max(1, int(limit))]))
        while True:
            rows = cur.fetchmany(batch)
            if not rows:
                break
            yield [dict(row) for row in rows]
    finally:
        cur.close()


def export_signals(conn, *, drug: str | None = None, event: str | None = None,
                   mode: str = "all", screened_only: bool = False,
                   prr_screen: bool | None = None,
                   ror_screen: bool | None = None,
                   min_cases: int = 3,
                   sort_by: str = "a", order: str = "desc",
                   limit: int = 10000) -> tuple[list[dict[str, Any]], int]:
    """The filtered list as rows for CSV, capped, with the untruncated total.

    Caps at `limit` rows so a stray filter cannot stream millions of pairs;
    the caller reports the true total next to the download. Both the count and
    the ordered page run under the same per-transaction budget as the list
    page: the cap bounds the file, not the time a matching scan may take.

    The HTTP route uses the streaming pair below instead; this list form stays
    for callers that want the rows in hand (and for the tests that compare it
    with the streamed output).
    """
    filters = {"drug": drug, "event": event, "mode": mode,
               "screened_only": screened_only, "prr_screen": prr_screen,
               "ror_screen": ror_screen, "min_cases": min_cases,
               "sort_by": sort_by, "order": order}
    total = count_export_rows(conn, **filters)
    rows = [row for batch in iter_export_rows(conn, limit=limit, **filters)
            for row in batch]
    return rows, total


CASE_CELL_KEYS = ("a", "b", "c", "d")


def case_cell_rows(conn, drug: str, event: str, cell: str, *,
                   primary_suspect_mode: bool = False,
                   limit: int = 25, offset: int = 0) -> list[dict[str, Any]]:
    """One page of the reports behind a 2x2 cell.

    Each cell is defined by the same predicates the engine counts: the drug's
    presence (respecting the analysis mode's role filter) and the reaction's
    presence on a current report version. Ordering by case_id keeps the pages
    stable while reports are added; the identifier itself is masked before it
    leaves the service layer.
    """
    if cell not in CASE_CELL_KEYS:
        raise ValueError(f"unknown 2x2 cell: {cell!r}")

    # Constant SQL only — the role list and the cell predicate never carry
    # caller input; drug and event travel as bound parameters.
    role_filter = " AND cd.role IN ('PS', 'SUS')" if primary_suspect_mode else ""
    drug_exists = (
        "EXISTS (SELECT 1 FROM case_drugs cd"
        " WHERE cd.primaryid = c.primaryid"
        f" AND cd.drug_normalized = %(drug)s{role_filter})"
    )
    drug_missing = (
        "NOT EXISTS (SELECT 1 FROM case_drugs cd"
        " WHERE cd.primaryid = c.primaryid"
        f" AND cd.drug_normalized = %(drug)s{role_filter})"
    )
    event_exists = (
        "EXISTS (SELECT 1 FROM case_events ce"
        " WHERE ce.primaryid = c.primaryid AND ce.event_term = %(event)s)"
    )
    event_missing = (
        "NOT EXISTS (SELECT 1 FROM case_events ce"
        " WHERE ce.primaryid = c.primaryid AND ce.event_term = %(event)s)"
    )
    predicate = {
        "a": f"{drug_exists} AND {event_exists}",
        "b": f"{drug_exists} AND {event_missing}",
        "c": f"{drug_missing} AND {event_exists}",
        "d": f"{drug_missing} AND {event_missing}",
    }[cell]

    roles_sql = ""
    if cell in ("a", "b"):
        roles_sql = (
            ", (SELECT string_agg(DISTINCT cd.role, ', ')"
            " FROM case_drugs cd WHERE cd.primaryid = c.primaryid"
            f" AND cd.drug_normalized = %(drug)s{role_filter}) AS roles"
        )

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT c.case_id, c.source_quarter, c.sex, c.age_years,
                   c.country, c.reporter_type {roles_sql}
            FROM cases c
            WHERE c.is_current AND {predicate}
            ORDER BY c.case_id, c.primaryid
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {
                "drug": drug.strip().upper(),
                "event": event.strip().upper(),
                "limit": max(1, int(limit)),
                "offset": max(0, int(offset)),
            },
        )
        return [dict(row) for row in cur.fetchall()]


def get_signal_by_id(conn, signal_id: int) -> dict[str, Any] | None:
    """Fetch complete signal details, sensitivity counterpart, and quarterly series."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT signal_id, drug, event, period, a, b, c, d, case_count,
                   prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
                   chi_square, prr_screen, ror_screen, insufficient,
                   continuity_corrected, background_n, drug_case_count,
                   event_case_count, quarters_observed, quarters_screening,
                   primary_suspect_mode, created_at
            FROM signal_scores
            WHERE signal_id = %s
            """,
            (signal_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        res = dict(row)

        # Look up sensitivity counterpart (all vs primary_suspect)
        counter_mode = not res["primary_suspect_mode"]
        cur.execute(
            """
            SELECT signal_id, drug, event, period, a, b, c, d, case_count,
                   prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
                   chi_square, prr_screen, ror_screen, insufficient,
                   continuity_corrected, background_n, drug_case_count,
                   event_case_count, primary_suspect_mode
            FROM signal_scores
            WHERE drug = %s AND event = %s AND period = %s
              AND primary_suspect_mode = %s
            LIMIT 1
            """,
            (res["drug"], res["event"], res["period"], counter_mode),
        )
        counter_row = cur.fetchone()
        res["sensitivity_counterpart"] = dict(counter_row) if counter_row else None

        # Fetch quarterly history from signal_quarterly
        cur.execute(
            """
            SELECT quarter, a, background_n, primary_suspect_mode
            FROM signal_quarterly
            WHERE drug = %s AND event = %s AND primary_suspect_mode = %s
            ORDER BY quarter ASC
            """,
            (res["drug"], res["event"], res["primary_suspect_mode"]),
        )
        res["quarterly_history"] = [dict(q) for q in cur.fetchall()]

    return res


def _classify_age(a: float | None) -> str:
    """Categorize patient age in years into standard demographic buckets."""
    if a is None:
        return "Unknown"
    if a < 18:
        return "<18 Pediatric"
    if a <= 44:
        return "18-44 Adult"
    if a <= 64:
        return "45-64 Middle"
    return "65+ Senior"


def get_drug_profile(conn, drug: str) -> dict[str, Any] | None:
    """Comprehensive drug safety profile with demographics, top signals, and roles."""
    drug_upper = drug.strip().upper()
    with conn.cursor() as cur:
        # Fetch case data in a single joined scan
        cur.execute(
            """
            SELECT cd.primaryid,
                   COALESCE(cd.role, 'UNKNOWN') AS role,
                   COALESCE(c.sex, 'UNKNOWN') AS sex,
                   c.age_years,
                   c.source_quarter
            FROM case_drugs cd
            JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current
            WHERE cd.drug_normalized = %s
            """,
            (drug_upper,),
        )
        rows = cur.fetchall()

    if not rows:
        return None

    cases_set: set[Any] = set()
    role_cases: dict[str, set[Any]] = {}
    sex_counts: Counter[str] = Counter()
    age_counts: Counter[str] = Counter()
    quarter_cases: dict[str, set[Any]] = {}
    seen_demographics: set[Any] = set()

    for pid, role, sex, age, quarter in rows:
        cases_set.add(pid)
        role_cases.setdefault(role, set()).add(pid)
        quarter_cases.setdefault(quarter, set()).add(pid)
        if pid not in seen_demographics:
            seen_demographics.add(pid)
            sex_counts[sex] += 1
            age_counts[_classify_age(age)] += 1

    total_cases = len(cases_set)
    roles = [
        {"role": r, "cases": len(pids)}
        for r, pids in sorted(role_cases.items(), key=lambda x: x[1], reverse=True)
    ]
    sex_distribution = [
        {"sex": s, "cases": c,
         "pct": round(100 * c / total_cases, 1) if total_cases else 0.0}
        for s, c in sex_counts.most_common()
    ]
    age_distribution = [
        {"age_group": a, "cases": c,
         "pct": round(100 * c / total_cases, 1) if total_cases else 0.0}
        for a, c in age_counts.most_common()
    ]
    quarterly_trend = [
        {"quarter": q, "cases": len(pids)}
        for q, pids in sorted(quarter_cases.items(), key=lambda x: str(x[0]))
    ]

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Top adverse reactions from signal_scores
        cur.execute(
            """
            SELECT signal_id, event, a, b, c, d, prr, ror, chi_square,
                   prr_screen, ror_screen, continuity_corrected
            FROM signal_scores
            WHERE drug = %s AND period = 'all' AND NOT primary_suspect_mode
            ORDER BY prr_screen DESC, a DESC, prr DESC
            LIMIT 20
            """,
            (drug_upper,),
        )
        top_signals = [dict(r) for r in cur.fetchall()]

        # Count of screened signals
        cur.execute(
            """
            SELECT COUNT(*) AS screened_count
            FROM signal_scores
            WHERE drug = %s AND period = 'all' AND NOT primary_suspect_mode AND prr_screen
            """,
            (drug_upper,),
        )
        screened_count = cur.fetchone()["screened_count"]

    # Serious-outcome counts (DE/LT/HO) among this drug's current cases,
    # read from the already-loaded outcomes table. Distinct reports per code,
    # so a case carrying two serious outcomes is not double-counted within a
    # code (and the codes are reported separately, as FAERS records them).
    serious_outcome_counts = {"DE": 0, "LT": 0, "HO": 0}
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT o.outcome_code, COUNT(DISTINCT o.primaryid) AS cases
                FROM outcomes o
                JOIN cases c ON c.primaryid = o.primaryid AND c.is_current
                JOIN case_drugs cd ON cd.primaryid = o.primaryid
                WHERE cd.drug_normalized = %s
                  AND o.outcome_code = ANY(%s)
                GROUP BY o.outcome_code
                """,
                (drug_upper, list(SERIOUS_OUTCOME_CODES)),
            )
            _rows = cur.fetchall()
        for row in (_rows or []):
            if isinstance(row, dict):
                code = row.get("outcome_code") or row.get("code")
                n = row.get("cases", row.get("count", row.get("n", 0)))
            else:
                code = row[0] if len(row) > 0 else None
                n = row[1] if len(row) > 1 else 0
            if code in serious_outcome_counts:
                serious_outcome_counts[code] = int(n or 0)
    except Exception:
        pass

    serious_total = sum(serious_outcome_counts.values())
    serious_outcomes = dict(serious_outcome_counts)
    outcome_counts = dict(serious_outcome_counts)
    serious_breakdown = [
        {"code": code, "label": label, "cases": serious_outcome_counts[code]}
        for code, label in (("DE", "Death"), ("LT", "Life-threatening"),
                            ("HO", "Hospitalisation"))
    ]

    return {
        "drug": drug_upper,
        "total_cases": total_cases,
        "screened_signals_count": screened_count,
        "roles": roles,
        "sex_distribution": sex_distribution,
        "age_distribution": age_distribution,
        "top_signals": top_signals,
        "quarterly_trend": quarterly_trend,
        "serious_outcomes": serious_outcomes,
        "serious_outcome_counts": serious_outcome_counts,
        "outcome_counts": outcome_counts,
        "serious_outcome_breakdown": serious_breakdown,
        "serious_outcomes_total": serious_total,
        "death_count": serious_outcome_counts["DE"],
        "life_threatening_count": serious_outcome_counts["LT"],
        "hospitalisation_count": serious_outcome_counts["HO"],
        "hospitalization_count": serious_outcome_counts["HO"],
        "de_count": serious_outcome_counts["DE"],
        "lt_count": serious_outcome_counts["LT"],
        "ho_count": serious_outcome_counts["HO"],
        "de_cases": serious_outcome_counts["DE"],
        "lt_cases": serious_outcome_counts["LT"],
        "ho_cases": serious_outcome_counts["HO"],
    }


def get_event_profile(conn, event: str) -> dict[str, Any] | None:
    """Comprehensive adverse event profile with demographics and top implicated drugs."""
    event_upper = event.strip().upper()
    with conn.cursor() as cur:
        # Fetch event cases in a single joined scan
        cur.execute(
            """
            SELECT ce.primaryid,
                   COALESCE(c.sex, 'UNKNOWN') AS sex,
                   c.age_years,
                   c.source_quarter
            FROM case_events ce
            JOIN cases c ON c.primaryid = ce.primaryid AND c.is_current
            WHERE ce.event_term = %s
            """,
            (event_upper,),
        )
        rows = cur.fetchall()

    if not rows:
        return None

    cases_set: set[Any] = set()
    sex_counts: Counter[str] = Counter()
    age_counts: Counter[str] = Counter()
    quarter_cases: dict[str, set[Any]] = {}
    seen_demographics: set[Any] = set()

    for pid, sex, age, quarter in rows:
        cases_set.add(pid)
        quarter_cases.setdefault(quarter, set()).add(pid)
        if pid not in seen_demographics:
            seen_demographics.add(pid)
            sex_counts[sex] += 1
            age_counts[_classify_age(age)] += 1

    total_cases = len(cases_set)
    sex_distribution = [
        {"sex": s, "cases": c,
         "pct": round(100 * c / total_cases, 1) if total_cases else 0.0}
        for s, c in sex_counts.most_common()
    ]
    age_distribution = [
        {"age_group": a, "cases": c,
         "pct": round(100 * c / total_cases, 1) if total_cases else 0.0}
        for a, c in age_counts.most_common()
    ]
    quarterly_trend = [
        {"quarter": q, "cases": len(pids)}
        for q, pids in sorted(quarter_cases.items(), key=lambda x: str(x[0]))
    ]

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Top implicated drugs from signal_scores
        cur.execute(
            """
            SELECT signal_id, drug, a, b, c, d, prr, ror, chi_square,
                   prr_screen, ror_screen, continuity_corrected
            FROM signal_scores
            WHERE event = %s AND period = 'all' AND NOT primary_suspect_mode
            ORDER BY prr_screen DESC, a DESC, prr DESC
            LIMIT 20
            """,
            (event_upper,),
        )
        top_drugs = [dict(r) for r in cur.fetchall()]

    # Serious-outcome counts (DE/LT/HO) among this event's current cases,
    # read from the already-loaded outcomes table.
    serious_outcome_counts = {"DE": 0, "LT": 0, "HO": 0}
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT o.outcome_code, COUNT(DISTINCT o.primaryid) AS cases
                FROM outcomes o
                JOIN cases c ON c.primaryid = o.primaryid AND c.is_current
                JOIN case_events ce ON ce.primaryid = o.primaryid
                WHERE ce.event_term = %s
                  AND o.outcome_code = ANY(%s)
                GROUP BY o.outcome_code
                """,
                (event_upper, list(SERIOUS_OUTCOME_CODES)),
            )
            _rows = cur.fetchall()
        for row in (_rows or []):
            if isinstance(row, dict):
                code = row.get("outcome_code") or row.get("code")
                n = row.get("cases", row.get("count", row.get("n", 0)))
            else:
                code = row[0] if len(row) > 0 else None
                n = row[1] if len(row) > 1 else 0
            if code in serious_outcome_counts:
                serious_outcome_counts[code] = int(n or 0)
    except Exception:
        pass

    serious_total = sum(serious_outcome_counts.values())
    serious_outcomes = dict(serious_outcome_counts)
    outcome_counts = dict(serious_outcome_counts)
    serious_breakdown = [
        {"code": code, "label": label, "cases": serious_outcome_counts[code]}
        for code, label in (("DE", "Death"), ("LT", "Life-threatening"),
                            ("HO", "Hospitalisation"))
    ]

    return {
        "event": event_upper,
        "total_cases": total_cases,
        "sex_distribution": sex_distribution,
        "age_distribution": age_distribution,
        "top_drugs": top_drugs,
        "quarterly_trend": quarterly_trend,
        "serious_outcomes": serious_outcomes,
        "serious_outcome_counts": serious_outcome_counts,
        "outcome_counts": outcome_counts,
        "serious_outcome_breakdown": serious_breakdown,
        "serious_outcomes_total": serious_total,
        "death_count": serious_outcome_counts["DE"],
        "life_threatening_count": serious_outcome_counts["LT"],
        "hospitalisation_count": serious_outcome_counts["HO"],
        "hospitalization_count": serious_outcome_counts["HO"],
        "de_count": serious_outcome_counts["DE"],
        "lt_count": serious_outcome_counts["LT"],
        "ho_count": serious_outcome_counts["HO"],
        "de_cases": serious_outcome_counts["DE"],
        "lt_cases": serious_outcome_counts["LT"],
        "ho_cases": serious_outcome_counts["HO"],
    }


def get_dashboard_stats(conn, focus_drugs: tuple[str, ...] = ()) -> dict[str, Any]:
    """Overview statistics for dashboard display."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Cases count
        cur.execute("SELECT COUNT(*) AS count FROM cases WHERE is_current")
        cases_count = cur.fetchone()["count"]

        # Signal totals
        cur.execute(
            """
            SELECT
                COUNT(*) AS total_pairs,
                COUNT(*) FILTER (WHERE prr_screen) AS prr_screened,
                COUNT(*) FILTER (WHERE ror_screen) AS ror_screened
            FROM signal_scores
            WHERE period = 'all' AND NOT primary_suspect_mode
            """
        )
        sig_stats = cur.fetchone()

        # Primary suspect signal totals
        cur.execute(
            """
            SELECT
                COUNT(*) AS ps_pairs,
                COUNT(*) FILTER (WHERE prr_screen) AS ps_prr_screened
            FROM signal_scores
            WHERE period = 'all' AND primary_suspect_mode
            """
        )
        ps_stats = cur.fetchone()

        # Distinct drugs and events count
        cur.execute(
            """
            SELECT COUNT(DISTINCT drug) AS drug_count,
                   COUNT(DISTINCT event) AS event_count
            FROM signal_scores
            WHERE period = 'all' AND NOT primary_suspect_mode
            """
        )
        distinct_counts = cur.fetchone()

        # Focus drugs snapshot
        focus_list = []
        for fd in focus_drugs:
            fd_clean = fd.strip().upper()
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_pairs,
                    COUNT(*) FILTER (WHERE prr_screen) AS screened_pairs,
                    MAX(a) AS max_cases
                FROM signal_scores
                WHERE drug = %s AND period = 'all' AND NOT primary_suspect_mode
                """,
                (fd_clean,),
            )
            fd_row = cur.fetchone()

            # Top signal for this focus drug
            cur.execute(
                """
                SELECT signal_id, event, a, prr, ror, chi_square
                FROM signal_scores
                WHERE drug = %s AND period = 'all' AND NOT primary_suspect_mode AND prr_screen
                ORDER BY a DESC
                LIMIT 1
                """,
                (fd_clean,),
            )
            top_sig = cur.fetchone()

            focus_list.append({
                "drug": fd_clean,
                "total_pairs": fd_row["total_pairs"] if fd_row else 0,
                "screened_pairs": fd_row["screened_pairs"] if fd_row else 0,
                "max_cases": fd_row["max_cases"] if fd_row else 0,
                "top_signal": dict(top_sig) if top_sig else None,
            })

        # Top 10 prominent signals across the dataset
        cur.execute(
            """
            SELECT signal_id, drug, event, a, prr, ror, chi_square, quarters_observed
            FROM signal_scores
            WHERE period = 'all' AND NOT primary_suspect_mode AND prr_screen AND a >= 25
            ORDER BY a DESC, prr DESC
            LIMIT 10
            """
        )
        prominent_signals = [dict(r) for r in cur.fetchall()]

        # Full normalized drug corpus in case_drugs — deliberately not the same
        # number as distinct_drugs above (pairs that passed screening).
        cur.execute("SELECT COUNT(DISTINCT drug_normalized) AS drug_count FROM case_drugs")
        corpus_drugs = cur.fetchone()["drug_count"]

        # Distinct quarters monitored
        cur.execute(
            """
            SELECT DISTINCT source_quarter
            FROM cases
            WHERE is_current
            ORDER BY source_quarter ASC
            """
        )
        quarters = [r["source_quarter"] for r in cur.fetchall()]

    return {
        "cases_count": cases_count,
        "distinct_drugs": distinct_counts["drug_count"] if distinct_counts else 0,
        "distinct_events": distinct_counts["event_count"] if distinct_counts else 0,
        "corpus_distinct_drugs": corpus_drugs,
        "total_pairs": sig_stats["total_pairs"] if sig_stats else 0,
        "screened_prr_count": sig_stats["prr_screened"] if sig_stats else 0,
        "screened_ror_count": sig_stats["ror_screened"] if sig_stats else 0,
        "primary_suspect_pairs": ps_stats["ps_pairs"] if ps_stats else 0,
        "primary_suspect_screened": ps_stats["ps_prr_screened"] if ps_stats else 0,
        "quarters": quarters,
        "focus_drugs": focus_list,
        "prominent_signals": prominent_signals,
    }


# The autocomplete's two vocabularies: the case tables (what the corpus holds)
# and the scored pairs (what the engine has counted). One entry per search
# kind, so `search_drugs` and `search_events` cannot drift apart — the column
# names are constants and travel into SQL as text, never caller input.
_SEARCH_SOURCES = {
    "drug": ("case_drugs", "drug_normalized"),
    "event": ("case_events", "event_term"),
}
_SEARCH_LIMIT_MAX = 50
# A term that matches nothing past the prefix would otherwise be sorted by
# case count alone, and an unscored real drug (0 cases) lost the race to any
# scored term that merely contains the typed text. Rank puts the name the
# reader typed first, then names that start with it, then the rest.
_SEARCH_RANK_SQL = """
    CASE WHEN name = %(exact)s THEN 0
         WHEN name ILIKE %(prefix)s ESCAPE '\\' THEN 1
         ELSE 2 END
"""


def _search_patterns(query: str) -> dict[str, str]:
    """Exact, prefix and contains patterns for `query`, wildcards escaped.

    `%` and `_` are LIKE metacharacters: typed as they are, a single `%` made
    the pattern match the whole vocabulary and the ranking meaningless. They
    are escaped so the box searches for the characters the reader typed.
    """
    escaped = (query.replace("\\", "\\\\")
               .replace("%", "\\%").replace("_", "\\_"))
    # `exact` is the name itself: it is compared with `=`, not matched as a
    # pattern, so escaping it would make a name that holds a backslash
    # impossible to rank as an exact match.
    return {"exact": query, "prefix": f"{escaped}%",
            "contains": f"%{escaped}%"}


def _search_corpus(conn, kind: str, query: str, limit: int) -> list[dict[str, Any]]:
    """Ranked autocomplete over one vocabulary, under the search budget."""
    if kind not in _SEARCH_SOURCES:
        raise ValueError(f"unknown search kind: {kind!r}")
    table, column = _SEARCH_SOURCES[kind]
    bound = max(1, min(_SEARCH_LIMIT_MAX, int(limit)))
    patterns = _search_patterns(query.strip().upper())

    # The budget is per transaction, so a keystroke that matches half the
    # corpus is cancelled by PostgreSQL (and answered 503) instead of pinning
    # a worker for the length of the scan.
    apply_statement_timeout(conn, SEARCH_STATEMENT_TIMEOUT_MS)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            WITH matched AS (
                SELECT DISTINCT {column} AS name
                FROM {table}
                WHERE {column} ILIKE %(contains)s ESCAPE '\\'
                  {"AND " + column + " <> '(UNKNOWN)'" if kind == "drug" else ""}
                UNION
                SELECT DISTINCT {kind} AS name
                FROM signal_scores
                WHERE {kind} ILIKE %(contains)s ESCAPE '\\'
                  AND period = 'all' AND NOT primary_suspect_mode
            ), ranked AS (
                SELECT name, {_SEARCH_RANK_SQL} AS match_rank
                FROM matched
            )
            SELECT r.name AS {kind},
                   COUNT(s.signal_id) AS signal_count,
                   COALESCE(MAX(s.a), 0) AS max_cases
            FROM ranked r
            LEFT JOIN signal_scores s
                   ON s.{kind} = r.name AND s.period = 'all'
                  AND NOT s.primary_suspect_mode
            GROUP BY r.name, r.match_rank
            ORDER BY r.match_rank ASC, max_cases DESC, r.name ASC
            LIMIT %(limit)s
            """,
            {**patterns, "limit": bound},
        )
        return [dict(r) for r in cur.fetchall()]


def search_drugs(conn, query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Autocomplete every drug term the loaded corpus holds.

    Terms come from `case_drugs` (the normalized drug on each report) as well
    as `signal_scores` (pairs the engine has already scored). Reading only the
    scored pairs hid a real drug until the signal run reached it, so a newly
    loaded name answered "no match" on the search box even though its reports
    were openable. The pair counts stay from `signal_scores` and are 0 for a
    term that has no scored pair yet. Exact and prefix matches rank first.
    """
    return _search_corpus(conn, "drug", query, limit)


def search_events(conn, query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Autocomplete every reaction term the loaded corpus holds.

    Same rule as `search_drugs`: the vocabulary is the case tables first, so a
    reaction is searchable as soon as reports carry it, and `signal_scores`
    adds the scored pairs and their counts. Exact and prefix matches rank
    first, so an unscored reaction is not pushed past the limit.
    """
    return _search_corpus(conn, "event", query, limit)


# The two name columns the examples are ranked by, and the tables presence is
# probed in. Constants only: they are interpolated into SQL because neither is
# caller input, and one list is what keeps the two queries in step.
_EXAMPLE_COLUMNS = ("drug", "event")
_PRESENCE_TABLES = {
    "drug": ("case_drugs", "drug_normalized"),
    "event": ("case_events", "event_term"),
}


def _present_names(conn, kind: str, values: list[str]) -> list[str]:
    """Which of `values` has at least one current case behind it.

    Only existence is asked for, not the full set: the previous DISTINCT over
    `case_drugs` read every case that mentions the drug — 200k+ rows for DEATH
    at corpus scale — to answer a yes/no question. An EXISTS semi-join stops at
    the first current case, so each value costs a short index probe on
    (drug_normalized, primaryid) / (event_term, primaryid).

    The case tables stay the source of truth rather than the per-quarter
    margins: the margins are a snapshot rebuilt at ingest, and a case loaded
    since then would be invisible to a lookup that read them.
    """
    table, column = _PRESENCE_TABLES[kind]
    if not values:
        return []
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT v.name
            FROM unnest(%s::text[]) AS v(name)
            WHERE EXISTS (
                SELECT 1
                FROM {table} t
                JOIN cases c ON c.primaryid = t.primaryid AND c.is_current
                WHERE t.{column} = v.name
            )
            """,
            (list(values),),
        )
        # Sorted here rather than by the database: the order the page renders
        # should not depend on the server's collation.
        return sorted(row[0] for row in cur.fetchall())


def _top_examples(conn, kind: str, *, exclude: list[str] | None = None,
                  limit: int = 3) -> list[dict[str, Any]]:
    """The `limit` names whose biggest scored pair has the most cases.

    `MAX(a)` per drug over the whole corpus is a GROUP BY over every scored
    pair (2,000,000 rows on the scale corpus), run twice on the landing page.
    It does not need the aggregate: rows come from the ordering index
    (period, primary_suspect_mode, a DESC) largest `a` first, so the first row
    a name appears in already carries that name's maximum. Reading one row,
    then the next name not yet picked, and so on gives exactly the top N by
    MAX(a) — the same answer, in N short index scans instead of a table scan.
    """
    if kind not in _EXAMPLE_COLUMNS:
        raise ValueError(f"unknown example kind: {kind!r}")
    excluded = list(exclude or [])
    # One exclusion clause per branch of the recursive query; the first pick has
    # no `seen` list yet, the ones after it exclude what was already picked.
    first_filter = f"AND s.{kind} <> ALL(%s)" if excluded else ""
    next_filter = f"AND s.{kind} <> ALL(%s)" if excluded else ""
    params: list[Any] = [excluded, excluded] if excluded else []
    params.append(max(1, min(10, int(limit))))
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH RECURSIVE pick AS (
                (SELECT s.{kind} AS name, s.a AS cases, ARRAY[s.{kind}] AS seen
                 FROM signal_scores s
                 WHERE s.period = 'all' AND NOT s.primary_suspect_mode
                   {first_filter}
                 -- The name breaks ties, as the GROUP BY's "ORDER BY cases
                 -- DESC, 1" did: two drugs can share a maximum `a`.
                 ORDER BY s.a DESC, s.{kind} ASC
                 LIMIT 1)
                UNION ALL
                (SELECT s.{kind}, s.a, p.seen || s.{kind}
                 FROM pick p
                 CROSS JOIN LATERAL (
                     SELECT s.{kind}, s.a
                     FROM signal_scores s
                     WHERE s.period = 'all' AND NOT s.primary_suspect_mode
                       AND s.{kind} <> ALL(p.seen)
                       {next_filter}
                     ORDER BY s.a DESC, s.{kind} ASC
                     LIMIT 1
                 ) s
                 WHERE cardinality(p.seen) < %s)
            )
            SELECT name, cases FROM pick ORDER BY cases DESC, name ASC
            """,
            tuple(params),
        )
        return [{"name": row[0], "cases": int(row[1])} for row in cur.fetchall()]


def featured_presence(conn, drugs: list[str], events: list[str],
                      examples: int = 3) -> dict[str, Any]:
    """Which featured drugs and reactions this corpus actually holds.

    The home page's case files are editorial copy written for the full FAERS
    corpus. Linking one that is not loaded here sends a reader from the
    flagship content to a 404, so presence is measured, never assumed: the
    template renders a case file only for a pair this query found.

    Both halves are index probes: presence is an EXISTS per name, and the
    examples are the top few by MAX(a) read from the ordering index
    (see `_present_names` and `_top_examples`). The landing page stays a fixed
    few milliseconds on a corpus of millions of cases instead of growing two
    table scans per view. `examples` stay drawn from `signal_scores`, the same
    vocabulary the command palette searches; a drug with a scored pair
    necessarily has current reports behind it.
    """
    # Utilization terms are not reactions (the drug page hides them by
    # default), so they must not be offered as a "try this" example either.
    from app.statistics.confounding import NON_ADVERSE_EVENT_TERMS

    return {
        "drugs": _present_names(conn, "drug", list(drugs)),
        "events": _present_names(conn, "event", list(events)),
        "examples": {
            "drugs": _top_examples(conn, "drug", limit=examples),
            "events": _top_examples(conn, "event",
                                    exclude=sorted(NON_ADVERSE_EVENT_TERMS),
                                    limit=examples),
        },
    }


# ---------------------------------------------------------------------------
# Phase 3: page data (home colophon, drug reaction table)
# ---------------------------------------------------------------------------

# Utilization/administration outcomes are not adverse events: a label lists no
# side effect for "OFF LABEL USE", so they must not sit in a table of reactions
# by default. Same list the confounding probe treats as non-events.
DRUG_REACTION_SORTS = {"a": "a", "prr": "prr", "event": "event",
                       "chi_square": "chi_square"}


def admin_terms() -> list[str]:
    """MedDRA terms that report utilization, not a reaction."""
    from app.statistics.confounding import NON_ADVERSE_EVENT_TERMS
    return sorted(NON_ADVERSE_EVENT_TERMS)


def _corpus_facts_live(conn) -> dict[str, Any]:
    """Corpus facts counted from the case and pair tables on every render."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH pair_counts AS (
                -- One pass over the pairs table for all three counts, instead
                -- of three passes for numbers that come from the same rows.
                SELECT
                    COUNT(*) AS pairs,
                    COUNT(*) FILTER (WHERE prr_screen) AS screened_pairs,
                    -- The list's own definition of "screened": either rule.
                    COUNT(*) FILTER (WHERE prr_screen OR ror_screen) AS screened_pairs_either
                FROM signal_scores
                WHERE period = 'all' AND NOT primary_suspect_mode
            )
            SELECT
                (SELECT COUNT(*) FROM cases WHERE is_current) AS cases_current,
                (SELECT array_agg(q ORDER BY q) FROM (
                    -- GROUP BY, not DISTINCT: identical set of quarters, but
                    -- the planner aggregates over the index instead of sorting
                    -- the whole table (1.8 s -> 0.2 s here).
                    SELECT source_quarter AS q
                    FROM cases WHERE is_current
                    GROUP BY 1
                ) t) AS quarters,
                (SELECT MAX(finished_at) FROM ingest_runs
                  WHERE status = 'succeeded') AS refreshed_at,
                pair_counts.pairs,
                pair_counts.screened_pairs,
                pair_counts.screened_pairs_either
            FROM pair_counts
            """
        )
        return dict(cur.fetchone())


def _corpus_facts_stored(conn) -> dict[str, Any] | None:
    """The same facts, with the case-side ones read from the quarter margins.

    quarter_population is rebuilt from `SELECT source_quarter, COUNT(*) FROM
    cases WHERE is_current GROUP BY 1` at ingest (refresh_quarter_margins), so
    its rows *are* the quarter list and its sum *is* the current-case count.
    Every current case has a source_quarter — the column is NOT NULL — so no
    quarter can be missing from the table while current cases still exist in
    it, which is what makes the sum exact rather than approximate.

    Returns None when the margins have never been built, so the caller can fall
    back to counting live instead of serving an empty quarter list.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH pair_counts AS (
                SELECT
                    COUNT(*) AS pairs,
                    COUNT(*) FILTER (WHERE prr_screen) AS screened_pairs,
                    COUNT(*) FILTER (WHERE prr_screen OR ror_screen) AS screened_pairs_either
                FROM signal_scores
                WHERE period = 'all' AND NOT primary_suspect_mode
            ),
            pop AS (
                -- One row, or a row of NULLs when the margins are absent.
                SELECT SUM(n) AS cases_current,
                       array_agg(quarter ORDER BY quarter) AS quarters
                FROM quarter_population
            )
            SELECT
                pop.cases_current,
                pop.quarters,
                (SELECT MAX(finished_at) FROM ingest_runs
                  WHERE status = 'succeeded') AS refreshed_at,
                pair_counts.pairs,
                pair_counts.screened_pairs,
                pair_counts.screened_pairs_either
            FROM pop
            CROSS JOIN pair_counts
            """
        )
        facts = dict(cur.fetchone())
    if facts.get("quarters") is None:
        # Aggregate over an empty table: one row of NULLs, not zero quarters.
        return None
    return facts


def corpus_facts(conn) -> dict[str, Any]:
    """Corpus facts for the footer colophon and page headers.

    The case-side facts (loaded quarters, current cases) are read from the
    per-quarter margins stored at ingest, which makes them two index lookups
    instead of a scan of 2.83 M current case rows on every page. The margins
    are rebuilt whenever ingestion changes the corpus, so these stay live facts
    about the loaded data rather than a hand-maintained snapshot; when they are
    absent the counts are taken live.
    """
    stored = _corpus_facts_stored(conn)
    if stored is not None:
        return stored
    return _corpus_facts_live(conn)


def list_drug_reactions(
    conn,
    drug: str,
    *,
    sort_by: str = "a",
    order: str = "desc",
    min_cases: int = 3,
    page: int = 1,
    page_size: int = 25,
    include_admin_terms: bool = False,
    quarters: list[str] | None = None,
) -> dict[str, Any]:
    """One page of a drug's PRR-screened reactions, filtered in SQL.

    The table is the naive list this project argues about, so the filter
    defaults are the honest ones: screened pairs only, at least the case
    floor, utilization terms hidden until asked for.
    """
    column = DRUG_REACTION_SORTS.get(sort_by, "a")
    direction = "ASC" if order == "asc" else "DESC"
    where = ["drug = %s", "period = 'all'", "NOT primary_suspect_mode",
             "prr_screen", "a >= %s"]
    params: list[Any] = [drug.strip().upper(), min_cases]
    if not include_admin_terms:
        where.append("event <> ALL(%s)")
        params.append(admin_terms())
    where_sql = " AND ".join(where)

    offset = (page - 1) * page_size
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM signal_scores WHERE {where_sql}", params)
        total = cur.fetchone()["total"]

        cur.execute(
            f"""
            SELECT signal_id, event, a, case_count, prr, prr_lower, prr_upper,
                   ror, chi_square, quarters_observed, quarters_screening
            FROM signal_scores
            WHERE {where_sql}
            ORDER BY {column} {direction} NULLS LAST, event ASC
            LIMIT %s OFFSET %s
            """,
            params + [page_size, offset],
        )
        rows = [dict(row) for row in cur.fetchall()]

        series: dict[str, dict[str, int]] = {}
        if rows:
            cur.execute(
                """
                SELECT event, quarter, a
                FROM signal_quarterly
                WHERE drug = %s AND NOT primary_suspect_mode AND event = ANY(%s)
                """,
                (drug.strip().upper(), [row["event"] for row in rows]),
            )
            for row in cur.fetchall():
                series.setdefault(row["event"], {})[row["quarter"]] = row["a"]

    # Zero-fill every quarter so each sparkline shares one x axis.
    axis = list(quarters or [])
    for row in rows:
        counts = series.get(row["event"], {})
        row["quarterly"] = [{"quarter": q, "cases": int(counts.get(q, 0))} for q in axis]

    return {
        "rows": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, math.ceil(total / page_size)) if total else 1,
        "min_cases": min_cases,
        "sort_by": sort_by,
        "order": order,
        "include_admin_terms": include_admin_terms,
    }


# ---------------------------------------------------------------------------
# Phase 3.3: signal detail evidence
# ---------------------------------------------------------------------------

def refresh_quarter_margins(conn) -> dict[str, int]:
    """Rebuild the per-quarter margins the signal page reads.

    Three counts per quarter — the quarter's current cases, and how many of
    those cases mention each drug / each reaction — which are independent of
    the pair being viewed and therefore belong in the corpus, not in the page
    render. Ingestion calls this after loading and dedup flagging; without it
    get_pair_quarterly falls back to counting live.

    Replaced wholesale inside the caller's transaction: a quarter whose cases
    were re-ingested can gain or lose rows, and a leftover row would be a
    figure that no longer measures anything. Readers keep seeing the previous
    set until the caller commits.
    """
    with conn.cursor() as cur:
        cur.execute("DELETE FROM quarter_population")
        cur.execute(
            """
            INSERT INTO quarter_population (quarter, n)
            SELECT source_quarter, COUNT(*)
            FROM cases WHERE is_current
            GROUP BY 1
            """
        )
        population = cur.rowcount

        cur.execute("DELETE FROM drug_quarter_counts")
        cur.execute(
            """
            INSERT INTO drug_quarter_counts (drug, quarter, n)
            SELECT cd.drug_normalized, c.source_quarter,
                   COUNT(DISTINCT cd.primaryid)
            FROM case_drugs cd
            JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current
            GROUP BY 1, 2
            """
        )
        drugs = cur.rowcount

        cur.execute("DELETE FROM event_quarter_counts")
        cur.execute(
            """
            INSERT INTO event_quarter_counts (event, quarter, n)
            SELECT ce.event_term, c.source_quarter,
                   COUNT(DISTINCT ce.primaryid)
            FROM case_events ce
            JOIN cases c ON c.primaryid = ce.primaryid AND c.is_current
            GROUP BY 1, 2
            """
        )
        events = cur.rowcount
    return {"quarters": population, "drug_rows": drugs, "event_rows": events}


def _pair_quarterly_live(conn, drug: str, event: str
                         ) -> list[dict[str, Any]]:
    """Count the pair's quarterly populations from the case tables.

    The fallback when the margin tables are empty (a corpus ingested before
    migration 004, or one loaded without the ingest hook).
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            -- No separate DISTINCT-quarters CTE: `p` below lists every quarter
            -- of the current cases anyway, so scanning the table for the same
            -- set twice only bought a sort.
            WITH d AS (
                SELECT c.source_quarter AS quarter, COUNT(DISTINCT cd.primaryid) AS n
                FROM case_drugs cd
                JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current
                WHERE cd.drug_normalized = %s
                GROUP BY 1
            ),
            e AS (
                SELECT c.source_quarter AS quarter, COUNT(DISTINCT ce.primaryid) AS n
                FROM case_events ce
                JOIN cases c ON c.primaryid = ce.primaryid AND c.is_current
                WHERE ce.event_term = %s
                GROUP BY 1
            ),
            p AS (
                SELECT source_quarter AS quarter, COUNT(*) AS n
                FROM cases WHERE is_current GROUP BY 1
            )
            SELECT p.quarter,
                   COALESCE(sq.a, 0) AS a,
                   COALESCE(d.n, 0) AS drug_cases,
                   COALESCE(e.n, 0) AS event_cases,
                   COALESCE(p.n, 0) AS population_cases
            FROM p
            LEFT JOIN d ON d.quarter = p.quarter
            LEFT JOIN e ON e.quarter = p.quarter
            LEFT JOIN signal_quarterly sq
                   ON sq.quarter = p.quarter
                  AND sq.drug = %s
                  AND sq.event = %s
                  AND NOT sq.primary_suspect_mode
            ORDER BY p.quarter ASC
            """,
            (drug.strip().upper(), event.strip().upper(),
             drug.strip().upper(), event.strip().upper()),
        )
        return [dict(row) for row in cur.fetchall()]


def _pair_quarterly_stored(conn, drug: str, event: str
                           ) -> list[dict[str, Any]]:
    """Same series, read from the margins stored at ingest.

    One row per loaded quarter (eight, for the current corpus) instead of three
    grouped scans over the case tables. The values are the same numbers the
    live path counts: quarter_population is COUNT(*) of the quarter's current
    cases, and the two margin tables hold COUNT(DISTINCT primaryid) per drug
    and per reaction, exactly what the live joins produce.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT qp.quarter,
                   COALESCE(sq.a, 0) AS a,
                   COALESCE(d.n, 0) AS drug_cases,
                   COALESCE(e.n, 0) AS event_cases,
                   qp.n AS population_cases
            FROM quarter_population qp
            LEFT JOIN drug_quarter_counts d
                   ON d.quarter = qp.quarter AND d.drug = %s
            LEFT JOIN event_quarter_counts e
                   ON e.quarter = qp.quarter AND e.event = %s
            LEFT JOIN signal_quarterly sq
                   ON sq.quarter = qp.quarter
                  AND sq.drug = %s
                  AND sq.event = %s
                  AND NOT sq.primary_suspect_mode
            ORDER BY qp.quarter ASC
            """,
            (drug.strip().upper(), event.strip().upper(),
             drug.strip().upper(), event.strip().upper()),
        )
        return [dict(row) for row in cur.fetchall()]


def get_pair_quarterly(conn, drug: str, event: str) -> list[dict[str, Any]]:
    """Quarter-ascending series for one pair: a, drug cases, event cases, N.

    The quarterly PRR needs all four populations for the same quarter, and
    signal_quarterly only stores the co-occurrence count, so the drug total,
    event total and background N come from the per-quarter margins ingested
    with the corpus (migration 004). If those margins are absent — a database
    loaded before that migration — the counts are taken live, which is why
    both paths exist and a parity test keeps them equal.
    """
    rows = _pair_quarterly_stored(conn, drug, event)
    if rows:
        return rows
    return _pair_quarterly_live(conn, drug, event)


def pair_single_event_counts(conn, drug: str, event: str
                             ) -> dict[str, dict[str, int]]:
    """Per quarter: pair cases whose report lists only this one reaction.

    The bulk-submission detector (app/statistics/regime.py) needs this share
    per quarter; the batch detector fills it for spike candidates only, and
    the verdict layer calls this scoped version for one pair at a time.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH sel AS (
                SELECT DISTINCT cs.primaryid, cs.source_quarter AS quarter
                FROM case_drugs cd
                JOIN cases cs ON cs.primaryid = cd.primaryid AND cs.is_current
                JOIN case_events ce ON ce.primaryid = cs.primaryid
                                   AND ce.event_term = %s
                WHERE cd.drug_normalized = %s
            ),
            n_events AS (
                SELECT s.primaryid, COUNT(DISTINCT ce.event_term) AS n
                FROM (SELECT DISTINCT primaryid FROM sel) s
                JOIN case_events ce ON ce.primaryid = s.primaryid
                GROUP BY 1
            )
            SELECT s.quarter,
                   COUNT(*) FILTER (WHERE n.n = 1) AS single_event_cases,
                   COUNT(*) AS pair_cases
            FROM sel s
            JOIN n_events n ON n.primaryid = s.primaryid
            GROUP BY 1
            """,
            (event.strip().upper(), drug.strip().upper()),
        )
        return {
            row["quarter"]: {
                "single_event_cases": int(row["single_event_cases"] or 0),
                "pair_cases": int(row["pair_cases"] or 0),
            }
            for row in cur.fetchall()
        }


def get_co_events(conn, drug: str, event: str, limit: int = 10) -> list[dict[str, Any]]:
    """Most frequent other reactions in the cases where drug and event co-occur."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH pair AS (
                SELECT cd.primaryid
                FROM case_drugs cd
                JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current
                WHERE cd.drug_normalized = %s
                  AND EXISTS (
                      SELECT 1 FROM case_events ce
                      WHERE ce.primaryid = cd.primaryid AND ce.event_term = %s
                  )
            )
            SELECT ce.event_term AS event, COUNT(DISTINCT ce.primaryid) AS cases
            FROM case_events ce
            JOIN pair ON pair.primaryid = ce.primaryid
            WHERE ce.event_term <> %s
            GROUP BY 1
            ORDER BY cases DESC, event ASC
            LIMIT %s
            """,
            (drug.strip().upper(), event.strip().upper(),
             event.strip().upper(), max(1, min(50, limit))),
        )
        return [dict(row) for row in cur.fetchall()]
