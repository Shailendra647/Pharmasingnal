"""Phase 3.4 signals list (docs/ux/03-pages.md).

Seeds one drug with four pairs so the pieces the page promises — the screened
filter, the mode toggle, sorting, the case floor, URL state, and a CSV export
that matches the view — can be checked against known rows.
"""
from __future__ import annotations

import csv
import io
import re

import psycopg2
import pytest

from app.api import create_app
from app.repositories import signal_repository as repo
from app.config import settings

DRUG = "ZZLSTDRUG"

SEED = [
    """
    INSERT INTO signal_scores
        (drug, event, period, a, b, c, d, case_count, prr, prr_lower, prr_upper,
         ror, ror_lower, ror_upper, chi_square, prr_screen, ror_screen,
         primary_suspect_mode, background_n, quarters_observed, quarters_screening)
    VALUES
        ('ZZLSTDRUG', 'ZZALPHA', 'all', 30, 5, 100, 900, 35, 5.00, 2.1, 9.9,
         4.1, 1.9, 8.8, 22.5, TRUE, TRUE, FALSE, 1035, 8, 8),
        ('ZZLSTDRUG', 'ZZBETA',  'all', 20, 4, 100, 900, 24, 1.20, 0.9, 1.6,
         1.3, 0.9, 1.9, 1.1, FALSE, TRUE, FALSE, 1024, 6, 4),
        ('ZZLSTDRUG', 'ZZGAMMA', 'all', 10, 3, 100, 900, 13, 1.05, 0.8, 1.4,
         1.0, 0.7, 1.5, 0.1, FALSE, FALSE, FALSE, 1013, 4, 2),
        ('ZZLSTDRUG', 'ZZALPHA', 'all', 26, 4, 90, 800, 30, 4.20, 1.9, 9.0,
         3.6, 1.7, 7.6, 18.0, TRUE, TRUE, TRUE, 920, 7, 7)
    ON CONFLICT DO NOTHING
    """,
]

CLEANUP = ["DELETE FROM signal_scores WHERE drug = %s"]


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
def seeded(test_db_url):
    for statement in SEED:
        _sql(test_db_url, statement)
    yield
    for statement in CLEANUP:
        _sql(test_db_url, statement, (DRUG,))


@pytest.fixture()
def client(test_db_url, seeded):
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


def _html(client, path: str) -> str:
    res = client.get(path)
    assert res.status_code == 200, path
    return re.sub(r"\s+", " ", res.get_data(as_text=True))


# ---------------------------------------------------------------------------
# the table and its filters
# ---------------------------------------------------------------------------
def test_default_view_lists_only_screened_pairs(client):
    html = _html(client, f"/signals?drug={DRUG}")
    assert "ZZALPHA" in html
    assert "ZZBETA" in html          # ROR screens, so it counts as screened
    assert "ZZGAMMA" not in html     # neither rule passed
    assert "Showing 1–2 of 2" in html


def test_unchecking_screened_shows_every_pair_above_the_floor(client):
    html = _html(client, f"/signals?drug={DRUG}&screened_only=0")
    assert "ZZGAMMA" in html
    assert "Showing 1–3 of 3" in html
    assert "screened and unscreened" in html


def test_mode_filter_selects_the_primary_suspect_analysis(client):
    all_mode = _html(client, f"/signals?drug={DRUG}")
    assert "ZZALPHA" in all_mode and "30" in all_mode

    ps_mode = _html(client, f"/signals?drug={DRUG}&mode=primary_suspect")
    assert "primary-suspect mode" in ps_mode
    assert "Showing 1–1 of 1" in ps_mode
    assert re.search(r"ZZALPHA.*?26", ps_mode), "primary-suspect row's case count is missing"


def test_min_cases_is_a_floor_not_an_exact_match(client):
    html = _html(client, f"/signals?drug={DRUG}&min_cases=25")
    assert "ZZALPHA" in html
    assert "ZZBETA" not in html
    assert "Showing 1–1 of 1" in html


def test_a_single_match_is_counted_in_the_singular(client):
    html = _html(client, f"/signals?drug={DRUG}&mode=primary_suspect")
    assert "1 pair matches this filter" in html


def test_empty_filter_explains_the_next_step(client):
    html = _html(client, "/signals?drug=ZZ-NOT-A-DRUG")
    assert "No matching pairs" in html
    assert "Reset the filters" in html


# ---------------------------------------------------------------------------
# URL state and sorting
# ---------------------------------------------------------------------------
def test_sorting_is_server_side_and_marks_the_header(client):
    html = _html(client, f"/signals?drug={DRUG}&sort_by=prr&order=asc")
    body = html.split("<tbody>")[1]
    first_row = body.split("<tr>")[1]
    assert "ZZBETA" in first_row        # 1.20 sorts before 5.00
    assert 'aria-sort="ascending"' in html


def test_every_link_carries_the_current_filters(client):
    html = _html(client, f"/signals?drug={DRUG}&min_cases=5&mode=primary_suspect")
    links = re.findall(r'href="([^"]*signals\?[^"]*)"', html)
    assert links
    for link in links:
        assert "drug=ZZLSTDRUG" in link
        assert "min_cases=5" in link
        assert "mode=primary_suspect" in link


def test_pagination_links_clamp_at_the_edges(client):
    html = _html(client, f"/signals?drug={DRUG}")
    assert "Page 1 of 1" in html
    assert 'aria-disabled="true"' in html


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------
def test_csv_matches_the_filtered_view(client, test_db_url):
    res = client.get(f"/signals.csv?drug={DRUG}")
    assert res.status_code == 200
    assert res.mimetype == "text/csv"
    assert "attachment" in res.headers["Content-Disposition"]

    rows = list(csv.reader(io.StringIO(res.get_data(as_text=True))))
    header, body = rows[0], rows[1:]
    assert header == repo.EXPORT_COLUMNS
    assert int(res.headers["X-Export-Rows"]) == len(body)
    assert len(body) == int(res.headers["X-Export-Total"])

    exported = {row[2]: row for row in body}
    assert set(exported) == {"ZZALPHA", "ZZBETA"}

    db_row = _sql(
        test_db_url,
        "SELECT a, prr FROM signal_scores WHERE drug = %s AND event = 'ZZALPHA' "
        "AND NOT primary_suspect_mode",
        (DRUG,),
    )[0]
    assert exported["ZZALPHA"][5] == str(db_row[0])          # a
    assert abs(float(exported["ZZALPHA"][9]) - float(db_row[1])) < 1e-9   # prr


def test_csv_honours_the_filters_and_the_sort(client):
    res = client.get(f"/signals.csv?drug={DRUG}&sort_by=prr&order=asc&screened_only=0")
    rows = list(csv.reader(io.StringIO(res.get_data(as_text=True))))[1:]
    events = [row[2] for row in rows]
    assert events == ["ZZGAMMA", "ZZBETA", "ZZALPHA"]


def test_csv_is_capped_and_reports_the_true_total(seeded, test_db_url):
    """A million-pair filter must not stream the whole table."""
    conn = psycopg2.connect(test_db_url)
    try:
        rows, total = repo.export_signals(conn, drug=DRUG, screened_only=True, limit=1)
    finally:
        conn.close()
    assert len(rows) == 1
    assert total == 2          # screened default: alpha + beta


# ---------------------------------------------------------------------------
# accessibility and hygiene
# ---------------------------------------------------------------------------
def test_form_controls_are_labelled_and_the_table_is_captioned(client):
    html = _html(client, f"/signals?drug={DRUG}")
    for control in ("f-drug", "f-event", "f-mode", "f-min", "f-screened", "f-sort", "f-order"):
        assert f'for="{control}"' in html, control
    assert "<caption>" in html
    assert "Skip to content" in html


def test_no_legacy_chrome_or_remote_assets(client):
    html = _html(client, f"/signals?drug={DRUG}")
    for legacy in ("glass-card", "data-table", "badge badge-", "stat-card"):
        assert legacy not in html, legacy
    remote = [
        url for url in re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
        if "localhost" not in url and "127.0.0.1" not in url
    ]
    assert remote == []
