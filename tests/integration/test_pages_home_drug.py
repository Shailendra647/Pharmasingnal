"""Phase 3 pages: home (3.1) and drug profile (3.2). See docs/ux/03-pages.md.

The tests seed one synthetic drug so the table's filters, sorting and
pagination can be checked against known rows, and assert that every number
rendered matches a direct SQL read of the same database — the page may filter
what it lists, but it may not invent a figure.
"""
from __future__ import annotations

import re
from unittest.mock import patch
from urllib.parse import unquote

import psycopg2
import pytest

from app.api import create_app

DRUG = "ZZTESTDRUG"

SEED = [
    """
    INSERT INTO cases (primaryid, case_id, source_quarter, is_current, sex, age_years)
    VALUES ('ZZP1', 'ZZC1', '2024q1', TRUE, 'F', 30),
           ('ZZP2', 'ZZC2', '2024q2', TRUE, 'M', 44)
    ON CONFLICT (primaryid) DO NOTHING
    """,
    """
    INSERT INTO case_drugs (primaryid, case_id, drug_seq, drug_normalized, role)
    VALUES ('ZZP1', 'ZZC1', '1', 'ZZTESTDRUG', 'PS'),
           ('ZZP2', 'ZZC2', '1', 'ZZTESTDRUG', 'SS')
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO signal_scores
        (drug, event, period, a, b, c, d, case_count, prr, prr_lower, prr_upper,
         ror, chi_square, primary_suspect_mode, prr_screen, ror_screen)
    VALUES
        ('ZZTESTDRUG', 'ZZ NAUSEA',  'all', 20,  5, 100, 1000, 25, 4.0,   1.5,   9.0,   3.0,  12.0, FALSE, TRUE,  TRUE),
        ('ZZTESTDRUG', 'ZZ RASH',    'all', 10,  2, 100, 1000, 12, 2.5,   1.1,   5.0,   2.0,   5.5, FALSE, TRUE,  TRUE),
        ('ZZTESTDRUG', 'OFF LABEL USE', 'all', 30, 6, 100, 1000, 36, 3.0,  2.0,   6.0,   2.4,   9.0, FALSE, TRUE,  TRUE),
        ('ZZTESTDRUG', 'ZZ FATIGUE', 'all',  5,  1, 100, 1000,  6, 1.2,   0.4,   3.0,   1.1,   0.2, FALSE, FALSE, FALSE)
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO signal_quarterly (drug, event, quarter, a, background_n, primary_suspect_mode)
    VALUES ('ZZTESTDRUG', 'ZZ NAUSEA', '2024q1', 12, 1000, FALSE),
           ('ZZTESTDRUG', 'ZZ NAUSEA', '2024q2', 8,  1000, FALSE)
    ON CONFLICT DO NOTHING
    """,
]

CLEANUP = [
    "DELETE FROM signal_quarterly WHERE drug = %s",
    "DELETE FROM signal_scores WHERE drug = %s",
    "DELETE FROM case_drugs WHERE drug_normalized = %s",
    "DELETE FROM cases WHERE primaryid IN ('ZZP1', 'ZZP2')",
]


def _sql(url: str, query: str, params: tuple = ()):
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
            if cur.description:
                return cur.fetchall()
            conn.commit()
            return None
    finally:
        conn.close()


def _refresh_margins(url: str) -> None:
    """The seed writes cases directly, bypassing ingestion, and the pages read
    the per-quarter margins ingestion maintains — so rebuild them here (the
    same contract test_signal_page.py relies on)."""
    from app.repositories.signal_repository import refresh_quarter_margins

    conn = psycopg2.connect(url)
    try:
        refresh_quarter_margins(conn)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def seeded(test_db_url):
    for statement in SEED:
        _sql(test_db_url, statement)
    _refresh_margins(test_db_url)
    yield
    for statement in CLEANUP:
        _sql(test_db_url, statement, (DRUG,))
    _refresh_margins(test_db_url)


@pytest.fixture()
def client(test_db_url, seeded):
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


def _html(client, path: str) -> str:
    """Rendered page with runs of whitespace collapsed, so assertions read
    against the text a person sees rather than the template's line breaks."""
    response = client.get(path)
    assert response.status_code == 200, path
    return re.sub(r"\s+", " ", response.get_data(as_text=True))


# ---------------------------------------------------------------------------
# 3.1 — home
# ---------------------------------------------------------------------------
def test_home_asks_the_question_and_reads_live_facts(client, test_db_url):
    html = _html(client, "/")
    assert "What is being reported about a drug" in html

    live = _sql(test_db_url, "SELECT count(*) FROM cases WHERE is_current")[0][0]
    assert f"N = {live:,} reports" in html
    first, last = _sql(
        test_db_url,
        "SELECT min(source_quarter), max(source_quarter) FROM cases WHERE is_current",
    )[0]
    assert f"FAERS {first}–{last}" in html

    refreshed = _sql(
        test_db_url,
        "SELECT max(finished_at) FROM ingest_runs WHERE status = 'succeeded'",
    )[0][0]
    if refreshed:  # fixtures may not have written an ingest run
        assert refreshed.strftime("%d %B %Y") in html


def test_home_links_only_to_drugs_and_reactions_this_corpus_holds(
        client, test_db_url):
    """A case file and a chip are promises that the page behind them exists.

    The editorial copy is written for the full FAERS corpus, and the loaded
    fixture does not hold those pairs, so the template must gate each one on a
    presence query. This asserts the property directly — every /drugs and
    /events link on the landing page resolves — rather than a link count, so a
    corpus that holds some of the four is covered too.
    """
    html = _html(client, "/")
    drugs = {row[0] for row in _sql(
        test_db_url,
        "SELECT DISTINCT cd.drug_normalized FROM case_drugs cd "
        "JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current")}
    # Examples are drawn from the scored pairs (the same source the command
    # palette searches), so that is the vocabulary a chip may name.
    scored = {row[0] for row in _sql(
        test_db_url,
        "SELECT DISTINCT event FROM signal_scores "
        "WHERE period = 'all' AND NOT primary_suspect_mode")}

    drug_links = {unquote(link) for link in
                  re.findall(r'href="/drugs/([^"?#]+)"', html)}
    event_links = {unquote(link) for link in
                   re.findall(r'href="/events/([^"?#]+)"', html)}
    assert drug_links, "the fixture holds drugs, so at least one example is due"
    assert drug_links <= drugs, drug_links - drugs
    assert event_links <= scored, event_links - scored
    # The four hard-coded case-file drugs are absent from this corpus, so no
    # link to one may be rendered.
    for drug, _ in (("DAPAGLIFLOZIN", "DEATH"),
                    ("DEPO-PROVERA", "MENINGIOMA"),
                    ("DUPIXENT", "CONDITION AGGRAVATED"),
                    ("ORGOVYX", "FATIGUE")):
        if drug not in drugs:
            assert f'href="/drugs/{drug}"' not in html, drug

    assert 'role="search"' in html and 'role="combobox"' in html
    assert 'class="ds-chips"' in html
    assert "How to read this" in html


def test_home_shows_a_case_file_only_when_its_pair_is_loaded(client):
    """One loaded pair renders one case file, under the singular heading."""
    corpus = {
        "cases_current": 1,
        "quarters": ["2024q1"],
        "quarter_first": "2024q1",
        "quarter_last": "2024q1",
        "refreshed_at": None,
        "pairs": 1,
        "screened_pairs": 1,
        "screened_pairs_either": 1,
    }
    featured = {
        "drugs": ["DAPAGLIFLOZIN"],
        "events": ["DEATH"],
        "examples": {"drugs": [], "events": []},
        "case_files_shown": 1,
    }
    with patch("app.api._signal_service") as factory:
        factory.return_value.get_corpus_facts.return_value = corpus
        factory.return_value.get_featured_presence.return_value = featured
        html = _html(client, "/")

    assert html.count('class="ds-casefile"') == 1
    assert 'href="/drugs/DAPAGLIFLOZIN"' in html
    assert ">Case files</h2>" in html, "the heading must not claim four"
    assert "Four case files" not in html
    assert "holds 1 of the four case files" in html


def test_home_counts_a_single_report_in_the_singular(client):
    one = {
        "cases_current": 1,
        "quarters": ["2024q1"],
        "quarter_first": "2024q1",
        "quarter_last": "2024q1",
        "refreshed_at": None,
        "pairs": 1,
        "screened_pairs": 1,
        "screened_pairs_either": 1,
    }
    with patch("app.api._signal_service") as factory:
        factory.return_value.get_corpus_facts.return_value = one
        html = _html(client, "/")

    assert re.search(r"1 report(?!s)", html), html
    assert re.search(r"1 screened pair(?!s)", html), html


def test_home_shows_only_the_search_box_without_a_corpus(client):
    """An empty deploy must not offer the case files or chips: each one is a
    /drugs or /events URL that would answer 404 until a corpus is loaded."""
    empty = {
        "cases_current": 0,
        "quarters": [],
        "quarter_first": None,
        "quarter_last": None,
        "refreshed_at": None,
        "pairs": 0,
        "screened_pairs": 0,
        "screened_pairs_either": 0,
    }
    with patch("app.api._signal_service") as factory:
        factory.return_value.get_corpus_facts.return_value = empty
        html = _html(client, "/")

    assert 'role="search"' in html and 'role="combobox"' in html
    assert "No corpus loaded" in html
    assert 'class="ds-casefile"' not in html
    assert 'class="ds-chips"' not in html
    assert 'href="/drugs/' not in html and 'href="/events/' not in html
    assert "How to read this" in html


def test_home_has_no_legacy_chrome(client):
    html = _html(client, "/")
    for legacy in ("glass-card", "stat-card", "stats-grid", "data-table",
                   "badge badge-", "SCIENTIFIC NOTICE", "pulse-dot"):
        assert legacy not in html, legacy
    # no stat-tile wall, and no PRR leaderboard table
    assert "ds-statline" not in html
    assert "<table" not in html


def test_home_makes_no_remote_requests(client):
    html = _html(client, "/")
    assert re.findall(r'(?:src|href)="(https?://[^"]+)"', html) == []


def test_featured_examples_still_rank_by_max_cases_per_name(test_db_url):
    """The chips answer the same as the GROUP BY they replaced.

    The landing page used to aggregate every scored pair twice on each view
    (measured 1.36 s of the 2.36 s its four queries cost at 2 M pairs) to get
    the top names by MAX(a). It now reads the same ranking off the
    (period, primary_suspect_mode, a DESC) index with a recursive walk, so
    this test pins the answer to the aggregate: same names, same case counts,
    same tie-break on the name.
    """
    from app.repositories import signal_repository as repo
    from app.statistics.confounding import NON_ADVERSE_EVENT_TERMS

    conn = psycopg2.connect(test_db_url)
    try:
        presence = repo.featured_presence(conn, [DRUG], ["ZZ NAUSEA"])
    finally:
        conn.close()

    expected_drugs = [
        {"name": name, "cases": int(cases)} for name, cases in _sql(
            test_db_url,
            """
            SELECT drug, MAX(a) AS cases
            FROM signal_scores
            WHERE period = 'all' AND NOT primary_suspect_mode
            GROUP BY 1
            ORDER BY cases DESC, 1
            LIMIT 3
            """,
        )
    ]
    expected_events = [
        {"name": name, "cases": int(cases)} for name, cases in _sql(
            test_db_url,
            """
            SELECT event, MAX(a) AS cases
            FROM signal_scores
            WHERE period = 'all' AND NOT primary_suspect_mode
              AND event <> ALL(%s)
            GROUP BY 1
            ORDER BY cases DESC, 1
            LIMIT 3
            """,
            (sorted(NON_ADVERSE_EVENT_TERMS),),
        )
    ]
    assert presence["examples"]["drugs"] == expected_drugs
    assert presence["examples"]["events"] == expected_events


def test_featured_presence_answers_what_the_case_tables_hold(test_db_url):
    """A name is offered only when a current case mentions it.

    Presence is an EXISTS per name rather than a DISTINCT over every case that
    mentions it (the DISTINCT read 200k+ rows for DEATH at corpus scale to
    answer a yes/no question). Both forms must agree: present, absent, and the
    known name that only exists in this fixture.
    """
    from app.repositories import signal_repository as repo

    # A case with one drug and one reaction, so both probes have something to
    # find and something to leave out.
    _sql(test_db_url,
         "INSERT INTO cases (primaryid, case_id, source_quarter, is_current) "
         "VALUES ('ZZP1', 'ZZC1', '2024q1', TRUE) ON CONFLICT DO NOTHING")
    _sql(test_db_url,
         "INSERT INTO case_drugs (primaryid, case_id, drug_seq, drug_normalized, role) "
         "VALUES ('ZZP1', 'ZZC1', '1', %s, 'PS') ON CONFLICT DO NOTHING",
         (DRUG,))
    _sql(test_db_url,
         "INSERT INTO case_events (primaryid, case_id, event_term) "
         "VALUES ('ZZP1', 'ZZC1', 'ZZ NAUSEA') ON CONFLICT DO NOTHING")
    try:
        conn = psycopg2.connect(test_db_url)
        try:
            presence = repo.featured_presence(
                conn, [DRUG, "NOT IN THIS CORPUS"],
                ["ZZ NAUSEA", "ZZ NOT A REACTION"])
        finally:
            conn.close()

        assert presence["drugs"] == [DRUG]
        assert presence["events"] == ["ZZ NAUSEA"]
        assert presence["drugs"] == sorted(
            row[0] for row in _sql(
                test_db_url,
                """
                SELECT DISTINCT cd.drug_normalized
                FROM case_drugs cd
                JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current
                WHERE cd.drug_normalized = ANY(%s)
                """,
                ([DRUG, "NOT IN THIS CORPUS"],),
            )
        )
        assert presence["events"] == sorted(
            row[0] for row in _sql(
                test_db_url,
                """
                SELECT DISTINCT ce.event_term
                FROM case_events ce
                JOIN cases c ON c.primaryid = ce.primaryid AND c.is_current
                WHERE ce.event_term = ANY(%s)
                """,
                (["ZZ NAUSEA", "ZZ NOT A REACTION"],),
            )
        )
    finally:
        _sql(test_db_url, "DELETE FROM case_events WHERE primaryid = 'ZZP1'")
        _sql(test_db_url, "DELETE FROM case_drugs WHERE primaryid = 'ZZP1'")
        _sql(test_db_url, "DELETE FROM cases WHERE primaryid = 'ZZP1'")


# ---------------------------------------------------------------------------
# 3.2 — drug page
# ---------------------------------------------------------------------------
def test_drug_header_counts_come_from_the_database(client, test_db_url):
    html = _html(client, f"/drugs/{DRUG}")
    assert f"/drugs/{DRUG}" in html
    total, ps = _sql(
        test_db_url,
        """
        SELECT count(DISTINCT cd.primaryid),
               count(DISTINCT cd.primaryid) FILTER (WHERE cd.role = 'PS')
        FROM case_drugs cd
        JOIN cases c ON c.primaryid = cd.primaryid AND c.is_current
        WHERE cd.drug_normalized = %s
        """,
        (DRUG,),
    )[0]
    assert f"{total:,}" in html
    assert f"{ps:,} name{'s' if ps == 1 else ''} it as the primary suspect" in html


def test_drug_table_lists_only_screened_rows(client):
    html = _html(client, f"/drugs/{DRUG}")
    assert "ZZ NAUSEA" in html and "ZZ RASH" in html
    assert "ZZ FATIGUE" not in html          # did not pass screening
    assert "Showing 1–2 of 2" in html


def test_utilization_terms_are_hidden_until_asked_for(client):
    default = _html(client, f"/drugs/{DRUG}")
    assert "OFF LABEL USE" not in default
    assert "hidden utilization terms: excluded" in default

    shown = _html(client, f"/drugs/{DRUG}?admin=1")
    assert "OFF LABEL USE" in shown
    assert "hidden utilization terms: shown" in shown


def test_min_cases_filter_and_its_url_state(client):
    html = _html(client, f"/drugs/{DRUG}?min_cases=15")
    assert "ZZ NAUSEA" in html
    assert "ZZ RASH" not in html
    # the filter survives in the sort links, so the view is linkable
    assert "min_cases=15" in html
    assert 'value="15"' in html


def test_sort_links_reverse_and_are_server_side(client):
    html = _html(client, f"/drugs/{DRUG}?sort=prr&order=asc")
    body = html.split("<tbody>")[1]
    first_row = body.split("<tr>")[1]
    assert "ZZ RASH" in first_row          # lower PRR sorts first ascending
    assert 'aria-sort="ascending"' in html
    assert "order=desc" in html            # clicking the active header flips it


def test_pagination_clamps_instead_of_erroring(client):
    html = _html(client, f"/drugs/{DRUG}?page=99")
    assert "Page 1 of 1" in html
    assert "page=1" in html                # links are clamped, never page=100


def test_unknown_drug_is_404(client):
    assert client.get("/drugs/ZZ-NOT-A-DRUG").status_code == 404


def test_drug_page_table_numbers_are_right_aligned_and_unclipped(client):
    html = _html(client, f"/drugs/{DRUG}")
    assert 'class="num"' in html
    assert "1,000" not in html             # b/d are never shown; only the 2x2 page prints them
    assert "20" in html
    for legacy in ("glass-card", "stats-grid", "data-table", "badge badge-"):
        assert legacy not in html, legacy
