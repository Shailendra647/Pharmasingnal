"""The signal page's 2x2 case drilldown.

Seeds one current report version per cell — 27 with drug and reaction, 2 with
the drug only, 2 with the reaction only and 1 with neither — so each cell's
listing can be matched to its stored count, pagination can be exercised at the
25-row boundary, and the masking rules can be checked against raw values the
page must not contain.
"""
from __future__ import annotations

import html as html_lib
import re

import psycopg2
import pytest

from app.api import create_app

DRUG = "ZZDRLDG"
EVENT = "ZZDRLEVT"
QUARTER = "2099Q3"
A_COUNT, B_COUNT, C_COUNT, D_COUNT = 27, 2, 2, 1
TOTAL = A_COUNT + B_COUNT + C_COUNT + D_COUNT


def _cases() -> list[tuple]:
    rows: list[tuple] = []
    for index in range(1, A_COUNT + 1):
        rows.append((f"ZCA{index:03d}", f"AA{1000 + index}", QUARTER, 62, "F",
                     "US", "MD"))
    for index in range(1, B_COUNT + 1):
        rows.append((f"ZCB{index:03d}", f"BB{1000 + index}", QUARTER, 30, "M",
                     "DE", "CN"))
    for index in range(1, C_COUNT + 1):
        rows.append((f"ZCC{index:03d}", f"CC{1000 + index}", QUARTER, None, None,
                     "FR", "PH"))
    for index in range(1, D_COUNT + 1):
        rows.append((f"ZCD{index:03d}", f"DD{1000 + index}", QUARTER, 71, "F",
                     "US", "LW"))
    return rows


def _seed(url: str) -> None:
    cases = _cases()
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO cases (primaryid, case_id, source_quarter, age_years,
                                   sex, country, reporter_type, is_current)
                VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (primaryid) DO NOTHING
                """,
                cases,
            )
            cur.executemany(
                """
                INSERT INTO case_drugs (primaryid, case_id, drug_seq,
                                        drug_normalized, role)
                VALUES (%s, %s, '1', %s, %s)
                """,
                [(pid, cid, DRUG, "SUS" if pid.startswith("ZCA") else "CON")
                 for pid, cid, *_ in cases[:A_COUNT + B_COUNT]],
            )
            cur.executemany(
                """
                INSERT INTO case_events (primaryid, case_id, event_term)
                VALUES (%s, %s, %s)
                """,
                [(pid, cid, EVENT) for pid, cid, *_ in
                 cases[:A_COUNT]
                 + cases[A_COUNT + B_COUNT:A_COUNT + B_COUNT + C_COUNT]],
            )
            cur.execute(
                """
                INSERT INTO signal_scores
                    (drug, event, period, a, b, c, d, case_count, prr,
                     prr_lower, prr_upper, ror, ror_lower, ror_upper,
                     chi_square, prr_screen, ror_screen, primary_suspect_mode,
                     background_n, quarters_observed, quarters_screening)
                VALUES (%s, %s, 'all', %s, %s, %s, %s, %s, 3.50, 2.00, 6.00,
                        3.70, 2.10, 6.50, 20.00, TRUE, TRUE, FALSE, %s, 1, 1)
                ON CONFLICT DO NOTHING
                """,
                (DRUG, EVENT, A_COUNT, B_COUNT, C_COUNT, D_COUNT, A_COUNT,
                 TOTAL),
            )
        conn.commit()
    finally:
        conn.close()


def _cleanup(url: str) -> None:
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM signal_scores WHERE drug = %s", (DRUG,))
            cur.execute("DELETE FROM cases WHERE primaryid LIKE 'ZC%'")
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def signal_id(test_db_url):
    _seed(test_db_url)
    conn = psycopg2.connect(test_db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT signal_id FROM signal_scores WHERE drug = %s AND event = %s "
                "AND period = 'all' AND NOT primary_suspect_mode",
                (DRUG, EVENT),
            )
            signal_id = cur.fetchone()[0]
    finally:
        conn.close()
    yield signal_id
    _cleanup(test_db_url)


@pytest.fixture()
def client(test_db_url, signal_id):
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


def _html(client, path: str) -> str:
    res = client.get(path)
    assert res.status_code == 200, path
    return re.sub(r"\s+", " ", html_lib.unescape(res.get_data(as_text=True)))


def _section(html: str) -> str:
    start = html.index('id="case-drilldown"')
    end = html.find('<section class="ds-section"', start)
    return html[start:end if end != -1 else len(html)]


def _cell_case_ids(conn, cell: str) -> list[str]:
    """Every case the cell lists, walked page by page.

    Cell d is "neither drug nor reaction", so on a shared test database it also
    matches the rows other modules seeded. Paging the whole cell and keeping
    the seeded identifiers is what makes the counts below independent of that
    pollution, and it exercises the offset boundary at the same time.
    """
    from app.repositories import signal_repository as repo

    ids: list[str] = []
    offset = 0
    while True:
        rows = repo.case_cell_rows(conn, DRUG, EVENT, cell, limit=200,
                                   offset=offset)
        ids.extend(row["case_id"] for row in rows)
        if len(rows) < 200:
            return ids
        offset += 200


def test_each_cell_predicate_finds_exactly_its_stored_count(test_db_url):
    """The listing must partition the same reports the stored cells counted."""
    _seed(test_db_url)
    seeded = {case_id for _, case_id, *_ in _cases()}
    conn = psycopg2.connect(test_db_url)
    try:
        expected = {"a": A_COUNT, "b": B_COUNT, "c": C_COUNT, "d": D_COUNT}
        seen: set[str] = set()
        for cell, count in expected.items():
            listed = [cid for cid in _cell_case_ids(conn, cell) if cid in seeded]
            assert len(listed) == count, cell
            assert not seen.intersection(listed), f"{cell} repeats another cell"
            seen.update(listed)
        # No seeded report is left out: the four cells partition the corpus.
        assert seen == seeded
    finally:
        conn.close()
        _cleanup(test_db_url)


def test_default_cell_lists_the_pair_reports_masked(client, signal_id):
    html = _html(client, f"/signals/{signal_id}")
    section = _section(html)
    assert "Trace the 2×2 to reports" in section
    assert "AA•••01·" in section
    # The raw identifiers and the exact age never reach the page.
    assert "AA1001" not in section
    assert "45–64" in section
    assert "Female" in section
    assert "SUS" in section
    assert "Page 1 of 2" in section


def test_each_cell_lists_only_its_own_reports(client, signal_id):
    only_b = _section(_html(client, f"/signals/{signal_id}?cell=b"))
    assert "BB•••01·" in only_b and "AA•••01·" not in only_b
    assert "CON" in only_b

    only_c = _section(_html(client, f"/signals/{signal_id}?cell=c"))
    assert "CC•••01·" in only_c and "AA•••01·" not in only_c
    assert "Drug role" not in only_c          # no drug row in these reports

    only_d = _section(_html(client, f"/signals/{signal_id}?cell=d"))
    assert "DD•••01·" in only_d and "AA•••01·" not in only_d


def test_cell_totals_match_the_stored_contingency_cells(client, signal_id):
    html = _html(client, f"/signals/{signal_id}")
    section = _section(html)
    assert f"({A_COUNT:,})" in section
    assert f"({D_COUNT:,})" in section
    assert f"{A_COUNT} reports" in section


def test_pagination_walks_the_cell_without_losing_it(client, signal_id):
    second = _section(_html(client, f"/signals/{signal_id}?cell=a&page=2"))
    assert "Page 2 of 2" in second
    assert "AA•••26·" in second and "AA•••27·" in second
    assert "AA•••01·" not in second
    assert "cell=a" in second

    clamped = _section(_html(client, f"/signals/{signal_id}?cell=a&page=99"))
    assert "Page 2 of 2" in clamped


def test_unknown_cell_falls_back_to_the_pair_reports(client, signal_id):
    section = _section(_html(client, f"/signals/{signal_id}?cell=zzz"))
    assert "Cell a" in section
    assert "AA•••01·" in section
