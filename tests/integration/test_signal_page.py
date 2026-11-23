"""Phase 3.3 signal detail page (docs/ux/03-pages.md).

A synthetic pair is seeded so every printed figure can be checked against the
row it came from: the verdict panel must grade only what it can measure, the
arithmetic must be the stored a/b/c/d, and the co-event shares must be of the
pair's own cases.
"""
from __future__ import annotations

import re

import psycopg2
import pytest

from app.api import create_app

DRUG = "ZZSDTRUG"
EVENT = "ZZSEVENT"

SEED = [
    """
    INSERT INTO cases (primaryid, case_id, source_quarter, is_current, sex, age_years)
    VALUES ('ZZS1', 'ZZSC1', '2024q1', TRUE, 'F', 40),
           ('ZZS2', 'ZZSC2', '2024q2', TRUE, 'M', 55),
           ('ZZS3', 'ZZSC3', '2024q3', TRUE, 'F', 61),
           ('ZZS4', 'ZZSC4', '2024q4', TRUE, 'M', 33)
    ON CONFLICT (primaryid) DO NOTHING
    """,
    """
    INSERT INTO case_drugs (primaryid, case_id, drug_seq, drug_normalized, role)
    VALUES ('ZZS1', 'ZZSC1', '1', 'ZZSDTRUG', 'PS'),
           ('ZZS2', 'ZZSC2', '1', 'ZZSDTRUG', 'PS'),
           ('ZZS3', 'ZZSC3', '1', 'ZZSDTRUG', 'SS'),
           ('ZZS4', 'ZZSC4', '1', 'ZZSDTRUG', 'SS')
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO case_events (primaryid, case_id, event_term)
    VALUES ('ZZS1', 'ZZSC1', 'ZZSEVENT'), ('ZZS2', 'ZZSC2', 'ZZSEVENT'),
           ('ZZS3', 'ZZSC3', 'ZZSEVENT'), ('ZZS4', 'ZZSC4', 'ZZSEVENT'),
           ('ZZS1', 'ZZSC1', 'ZZCO1'),    ('ZZS2', 'ZZSC2', 'ZZCO1'),
           ('ZZS3', 'ZZSC3', 'ZZCO2')
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO signal_scores
        (drug, event, period, a, b, c, d, case_count, prr, prr_lower, prr_upper,
         ror, ror_lower, ror_upper, chi_square, prr_screen, ror_screen,
         primary_suspect_mode, background_n, drug_case_count, event_case_count,
         quarters_observed, quarters_screening)
    VALUES
        ('ZZSDTRUG', 'ZZSEVENT', 'all', 4, 10, 100, 1000, 4,
         3.142857, 2.1, 4.7, 2.9, 1.9, 4.4, 8.0, TRUE, TRUE, FALSE,
         1114, 14, 104, 4, 1),
        ('ZZSDTRUG', 'ZZSEVENT', 'all', 2, 8, 60, 900, 2,
         2.8, 1.6, 4.9, 2.4, 1.4, 4.1, 5.0, TRUE, TRUE, TRUE,
         970, 10, 62, 3, 1)
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO signal_quarterly (drug, event, quarter, a, background_n, primary_suspect_mode)
    VALUES ('ZZSDTRUG', 'ZZSEVENT', '2024q1', 1, 1114, FALSE),
           ('ZZSDTRUG', 'ZZSEVENT', '2024q2', 1, 1114, FALSE),
           ('ZZSDTRUG', 'ZZSEVENT', '2024q3', 1, 1114, FALSE),
           ('ZZSDTRUG', 'ZZSEVENT', '2024q4', 1, 1114, FALSE)
    ON CONFLICT DO NOTHING
    """,
]

CLEANUP = [
    "DELETE FROM signal_quarterly WHERE drug = %s",
    "DELETE FROM signal_scores WHERE drug = %s",
    "DELETE FROM case_events WHERE primaryid IN ('ZZS1','ZZS2','ZZS3','ZZS4')",
    "DELETE FROM case_drugs WHERE drug_normalized = %s",
    "DELETE FROM cases WHERE primaryid IN ('ZZS1','ZZS2','ZZS3','ZZS4')",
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


@pytest.fixture()
def pair(test_db_url):
    for statement in SEED:
        _sql(test_db_url, statement)
    # The seed writes cases directly, bypassing ingestion, so the per-quarter
    # margins ingestion rebuilds are refreshed here: the page reads them.
    from app.repositories.signal_repository import refresh_quarter_margins

    conn = psycopg2.connect(test_db_url)
    try:
        refresh_quarter_margins(conn)
        conn.commit()
    finally:
        conn.close()
    yield
    for statement in CLEANUP:
        _sql(test_db_url, statement, (DRUG,))


@pytest.fixture()
def client(test_db_url, pair):
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


def _signal_id(test_db_url: str, mode: bool = False) -> int:
    return _sql(
        test_db_url,
        "SELECT signal_id FROM signal_scores WHERE drug = %s AND event = %s "
        "AND primary_suspect_mode = %s",
        (DRUG, EVENT, mode),
    )[0][0]


def _page(client, test_db_url, mode: bool = False) -> str:
    res = client.get(f"/signals/{_signal_id(test_db_url, mode)}")
    assert res.status_code == 200
    return re.sub(r"\s+", " ", res.get_data(as_text=True))


# ---------------------------------------------------------------------------
# structure
# ---------------------------------------------------------------------------
def test_page_leads_with_the_verdict_panel(client, test_db_url):
    html = _page(client, test_db_url)
    assert "How far can you trust this?" in html
    # Anchor on the section elements rather than on their wording: prose added
    # anywhere on the page (a new panel's eyebrow, say) would otherwise move a
    # phrase's first occurrence and break the comparison for no real reason.
    sections = re.findall(r'<section[^>]*aria-labelledby="([^"]+)"', html)
    assert sections, "no labelled sections rendered"
    assert sections[0] == "verdict-eyebrow", f"the page does not lead with the verdict: {sections}"
    briefed = ["verdict-eyebrow", "meaning-title", "evidence-title", "computed-title"]
    positions = [sections.index(name) for name in briefed]
    assert positions == sorted(positions), f"sections are out of the briefed order: {sections}"
    # the verdict comes before the number it judges
    assert sections.index("verdict-eyebrow") < sections.index("meaning-title")


def test_verdict_is_insufficient_when_history_cannot_be_evaluated(client, test_db_url):
    html = _page(client, test_db_url)
    # 4 quarters with 1 drug case each: below qprofile's 10-case exposure floor
    assert "Insufficient evidence" in html
    assert "no evaluable quarters" in html
    assert "ds-verdict--insufficient" in html


def test_checks_are_measured_not_asserted(client, test_db_url):
    html = _page(client, test_db_url)
    assert "Quarterly consistency" in html
    assert "Screening rules" in html
    assert "Primary-suspect robustness" in html
    # the stored primary-suspect row still screens, so this check passes
    assert "primary-suspect PRR 2.80 (still screens)" in html
    assert "χ² 8.0 (≥ 4), a = 4" in html
    # Phase 4: the verdict layer scores the reporting dimensions too
    for label in ("Submission burst", "Notoriety ramp",
                  "Confounding by indication", "Label status"):
        assert label in html, label
    assert "Not scored on this page yet" not in html


def test_plain_words_sentence_and_the_arithmetic_match_the_row(client, test_db_url):
    html = _page(client, test_db_url)
    assert "is reported <strong>3.14×</strong>" in html
    for cell in ("4 reports carry both", "10 carry the drug without",
                 "100 carry the reaction without", "1,000 carry neither"):
        assert cell in html, cell
    # PRR = [a/(a+b)] / [c/(c+d)] with the actual numbers, computed not quoted
    assert "= [4/14] / [100/1100]" in html
    assert "= 0.285714 / 0.090909" in html
    assert "= 3.1429" in html


def test_co_events_are_listed_with_pair_case_shares(client, test_db_url):
    html = _page(client, test_db_url)
    assert "ZZCO1" in html and "ZZCO2" in html
    body = html.split("Most frequent co-reported reactions")[1]
    assert "50.0%" in body     # ZZCO1 in 2 of the 4 pair cases
    assert "25.0%" in body     # ZZCO2 in 1 of 4


def test_evidence_charts_receive_plottable_data(client, test_db_url):
    html = _page(client, test_db_url)
    forest = re.search(r"data-rows='([^']+)'", html)
    assert forest, "no forest data"
    # the JSON escapes the em dash, so match the stable words
    assert "PRR" in forest.group(1) and "all suspect" in forest.group(1)
    assert "primary suspect" in forest.group(1)
    series = re.search(r"data-cases='([^']+)'", html)
    assert series and series.group(1).strip().startswith("[")


def test_page_offers_citation_and_download(client, test_db_url):
    html = _page(client, test_db_url)
    signal_id = _signal_id(test_db_url)
    assert f"/api/signals/{signal_id}" in html
    assert "PharmaSignal. ZZSDTRUG / ZZSEVENT, signal #" in html
    assert 'id="copy-citation"' in html
    assert f"/drugs/{DRUG}" in html and f"/events/{EVENT}" in html


def test_cite_block_quotes_the_stored_fingerprint_and_release(client, test_db_url):
    """The block must be re-checkable: same fingerprint as the stored row, and
    the release the page actually measured against."""
    from psycopg2.extras import RealDictCursor

    from app.repositories.dossier_repository import (
        FINGERPRINT_COLUMNS, figures_fingerprint)
    from app.repositories.signal_repository import corpus_facts

    html = _page(client, test_db_url)
    signal_id = _signal_id(test_db_url)

    conn = psycopg2.connect(test_db_url)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"SELECT {', '.join(FINGERPRINT_COLUMNS)} FROM signal_scores "
                "WHERE signal_id = %s", (signal_id,))
            fingerprint = figures_fingerprint(dict(cur.fetchone()))
        # The same facts the route prints from: the stored margins when they
        # exist, the live count otherwise.
        quarters = corpus_facts(conn)["quarters"]
    finally:
        conn.close()
    first, last = quarters[0], quarters[-1]

    assert "Cite this page" in html
    assert "Figures fingerprint" in html and fingerprint in html
    assert f"FAERS {first}–{last}" in html
    assert "Corpus release" in html
    # The Biblatex/BibTeX entry carries the same identifiers, the permalink and
    # the retrieval date, and is offered as a copy button.
    assert f"@misc{{pharmasignal_signal_{signal_id}," in html
    assert f"figures fingerprint {fingerprint}" in html
    assert ("\\url{http://localhost/signals/" + str(signal_id) + "}") in html
    assert 'id="bibtex"' in html and 'id="copy-bibtex"' in html
    assert re.search(r"retrieved \d{4}-\d{2}-\d{2}", html), html


def test_investigation_panel_carries_a_token_for_this_pair(client, test_db_url):
    """The panel's fetch is gated: the page must mint a token for this pair,
    or the auto-run arrives unauthenticated and gets a 401."""
    from app.api.protection import verify_pair_token

    html = client.get(f"/signals/{_signal_id(test_db_url)}").get_data(as_text=True)
    match = re.search(r'id="ai-investigation"[^>]*data-token="([^"]+)"', html)
    assert match, "investigation panel has no data-token"
    assert verify_pair_token(match.group(1), DRUG, EVENT)


def test_primary_suspect_signal_renders_too(client, test_db_url):
    html = _page(client, test_db_url, mode=True)
    assert "Primary-suspect analysis" in html
    assert "ZZSDTRUG" in html


# ---------------------------------------------------------------------------
# hygiene
# ---------------------------------------------------------------------------
def test_unknown_signal_is_404(client):
    assert client.get("/signals/999999999").status_code == 404


def test_no_legacy_chrome_or_remote_assets(client, test_db_url):
    html = _page(client, test_db_url)
    for legacy in ("glass-card", "data-table", "badge badge-", "stat-card", "pulse-dot"):
        assert legacy not in html, legacy
    # the permalink is deliberately absolute and same-origin; nothing may be
    # fetched from a third party
    remote = [
        url for url in re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
        if "localhost" not in url and "127.0.0.1" not in url
    ]
    assert remote == []


# ---------------------------------------------------------------------------
# per-quarter margins (migration 004)
# ---------------------------------------------------------------------------
def test_stored_margins_equal_the_live_counts(test_db_url, pair):
    """Precomputing must not change a figure: stored == live, row for row."""
    from app.repositories import signal_repository as repo

    conn = psycopg2.connect(test_db_url)
    try:
        stored = repo.get_pair_quarterly(conn, DRUG, EVENT)
        live = repo._pair_quarterly_live(conn, DRUG, EVENT)
    finally:
        conn.close()
    assert stored == live
    seeded = [r for r in stored if r["quarter"] in
              ("2024q1", "2024q2", "2024q3", "2024q4")]
    assert [r["a"] for r in seeded] == [1, 1, 1, 1]
    assert [r["drug_cases"] for r in seeded] == [1, 1, 1, 1]
    assert [r["event_cases"] for r in seeded] == [1, 1, 1, 1]
    assert all(r["population_cases"] >= 1 for r in seeded)


def test_stored_corpus_facts_equal_the_live_counts(test_db_url, pair):
    """The footer's quarter list and N must be the same either way."""
    from app.repositories import signal_repository as repo

    conn = psycopg2.connect(test_db_url)
    try:
        stored = repo._corpus_facts_stored(conn)
        live = repo._corpus_facts_live(conn)
    finally:
        conn.close()
    assert stored is not None
    assert stored == live
    assert stored["quarters"] == sorted(stored["quarters"])


def test_corpus_facts_fall_back_to_counting_when_margins_are_absent(test_db_url, pair):
    from app.repositories import signal_repository as repo

    conn = psycopg2.connect(test_db_url)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM quarter_population")
        assert repo._corpus_facts_stored(conn) is None
        assert repo.corpus_facts(conn) == repo._corpus_facts_live(conn)
        conn.rollback()
    finally:
        conn.close()


def test_page_does_not_scan_the_case_tables_for_corpus_facts(
        test_db_url, pair, monkeypatch):
    """Regression: the footer reads the margins, it does not count cases."""
    from app.repositories import signal_repository as repo

    def live_scan(*args, **kwargs):
        raise AssertionError("signal page counted corpus facts from the case tables")

    monkeypatch.setattr(repo, "_corpus_facts_live", live_scan)
    html = _page(create_app(database_url=test_db_url).test_client(), test_db_url)
    assert "ZZSDTRUG" in html


def test_page_reads_stored_margins_without_counting_the_corpus(
        test_db_url, pair, monkeypatch):
    """Regression: rendering the page must not run the live aggregates."""
    from app.repositories import signal_repository as repo

    def live_scan(*args, **kwargs):
        raise AssertionError("signal page ran the live per-quarter aggregate")

    monkeypatch.setattr(repo, "_pair_quarterly_live", live_scan)
    html = _page(create_app(database_url=test_db_url).test_client(), test_db_url)
    assert "ZZSDTRUG" in html
