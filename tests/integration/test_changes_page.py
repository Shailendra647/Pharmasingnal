"""The /changes page against seeded stored scores and dossier copies.

The page is a read-only diff, so the fixture writes exactly the tables it
reads: per-quarter margins, quarterly pair counts, the pooled score rows, and
two dossier copies per pair. Nothing below writes to the case tables.
"""
from __future__ import annotations

import re
from unittest.mock import patch

import psycopg2
import pytest

from app.api import create_app
from app.services.changes_service import ChangesService

DRUG = "ZZCHDRUG"
QUARTERS = ("2099Q1", "2099Q2", "2099Q3")

SEED = [
    """
    INSERT INTO quarter_population (quarter, n) VALUES
        ('2099Q1', 1000), ('2099Q2', 1000), ('2099Q3', 1000)
    ON CONFLICT (quarter) DO UPDATE SET n = EXCLUDED.n
    """,
    """
    INSERT INTO drug_quarter_counts (drug, quarter, n) VALUES
        ('ZZCHDRUG', '2099Q1', 100), ('ZZCHDRUG', '2099Q2', 100),
        ('ZZCHDRUG', '2099Q3', 100)
    ON CONFLICT (drug, quarter) DO UPDATE SET n = EXCLUDED.n
    """,
    """
    INSERT INTO event_quarter_counts (event, quarter, n) VALUES
        ('ZZCHALPHA', '2099Q1', 50), ('ZZCHALPHA', '2099Q2', 50),
        ('ZZCHALPHA', '2099Q3', 50),
        ('ZZCHBETA', '2099Q1', 50), ('ZZCHBETA', '2099Q2', 50),
        ('ZZCHBETA', '2099Q3', 50),
        ('ZZCHGAMMA', '2099Q1', 40), ('ZZCHGAMMA', '2099Q2', 40),
        ('ZZCHGAMMA', '2099Q3', 40)
    ON CONFLICT (event, quarter) DO UPDATE SET n = EXCLUDED.n
    """,
    """
    INSERT INTO signal_quarterly
        (drug, event, quarter, a, background_n, primary_suspect_mode) VALUES
        ('ZZCHDRUG', 'ZZCHALPHA', '2099Q1', 0, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHALPHA', '2099Q2', 0, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHALPHA', '2099Q3', 12, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHBETA', '2099Q1', 5, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHBETA', '2099Q2', 12, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHBETA', '2099Q3', 0, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHGAMMA', '2099Q1', 10, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHGAMMA', '2099Q2', 10, 1000, FALSE),
        ('ZZCHDRUG', 'ZZCHGAMMA', '2099Q3', 10, 1000, FALSE)
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO signal_scores
        (drug, event, period, a, b, c, d, case_count, prr, prr_lower,
         prr_upper, ror, ror_lower, ror_upper, chi_square, prr_screen,
         ror_screen, primary_suspect_mode, background_n, quarters_observed,
         quarters_screening)
    VALUES
        ('ZZCHDRUG', 'ZZCHALPHA', 'all', 12, 88, 38, 862, 12, 2.90, 1.5, 5.6,
         3.0, 1.5, 6.0, 10.0, TRUE, TRUE, FALSE, 1000, 1, 1),
        ('ZZCHDRUG', 'ZZCHBETA', 'all', 17, 83, 33, 867, 17, 4.00, 2.0, 8.0,
         4.2, 2.0, 8.8, 20.0, TRUE, TRUE, FALSE, 1000, 2, 2),
        ('ZZCHDRUG', 'ZZCHGAMMA', 'all', 30, 70, 90, 810, 30, 3.10, 1.8, 5.3,
         3.3, 1.9, 5.7, 28.0, TRUE, TRUE, FALSE, 1000, 3, 3)
    ON CONFLICT DO NOTHING
    """,
    """
    INSERT INTO investigation_dossier_copies
        (drug, event, mode, investigation_type, corpus_revision,
         figures_fingerprint, report_sha256, signal_id, status, figures,
         report, computed_at)
    VALUES
        ('ZZCHDRUG', 'ZZCHALPHA', 'all', 'comprehensive', 'corpus-1',
         'figures-1', 'report-1', NULL, 'VERIFIED', '{}'::jsonb,
         '{}'::jsonb, now() - interval '2 days'),
        ('ZZCHDRUG', 'ZZCHALPHA', 'all', 'comprehensive', 'corpus-2',
         'figures-1', 'report-2', NULL, 'VERIFIED', '{}'::jsonb,
         '{}'::jsonb, now() - interval '1 day'),
        ('ZZCHDRUG', 'ZZCHGAMMA', 'all', 'comprehensive', 'corpus-1',
         'figures-1', 'report-1', NULL, 'VERIFIED', '{}'::jsonb,
         '{}'::jsonb, now() - interval '2 days'),
        ('ZZCHDRUG', 'ZZCHGAMMA', 'all', 'comprehensive', 'corpus-1',
         'figures-1', 'report-1', NULL, 'VERIFIED', '{}'::jsonb,
         '{}'::jsonb, now() - interval '1 day')
    ON CONFLICT DO NOTHING
    """,
]

CLEANUP = [
    ("DELETE FROM investigation_dossier_copies WHERE drug = %s", (DRUG,)),
    ("DELETE FROM signal_scores WHERE drug = %s", (DRUG,)),
    ("DELETE FROM signal_quarterly WHERE drug = %s", (DRUG,)),
    ("DELETE FROM drug_quarter_counts WHERE drug = %s", (DRUG,)),
    ("DELETE FROM event_quarter_counts WHERE event = ANY(%s)",
     (["ZZCHALPHA", "ZZCHBETA", "ZZCHGAMMA"],)),
    ("DELETE FROM quarter_population WHERE quarter = ANY(%s)", (list(QUARTERS),)),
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
def client(test_db_url):
    for statement in SEED:
        _sql(test_db_url, statement)
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    yield app.test_client()
    for statement, params in CLEANUP:
        _sql(test_db_url, statement, params)


def _section(html: str, anchor: str) -> str:
    start = html.index(f'id="{anchor}"')
    end = html.find('<section class="ds-section"', start)
    return html[start:end if end != -1 else len(html)]


def test_changes_page_compares_the_two_latest_quarters(client):
    res = client.get("/changes")
    assert res.status_code == 200
    html = re.sub(r"\s+", " ", res.get_data(as_text=True))
    assert "2099Q2" in html and "2099Q3" in html
    assert "What changed" in html


def test_a_single_candidate_is_counted_in_the_singular(client):
    """The header's "N pair(s) met the case floor" is pluralized in the template."""
    real = ChangesService.refresh_report

    def one(self, **kwargs):
        return {**real(self, **kwargs), "candidates": 1}

    with patch.object(ChangesService, "refresh_report", one):
        html = re.sub(r"\s+", " ",
                      client.get("/changes").get_data(as_text=True))
    assert "1 pair met" in html


def test_screening_changes_list_appeared_and_dropped_pairs(client):
    html = re.sub(r"\s+", " ",
                  client.get("/changes").get_data(as_text=True))
    section = _section(html, "screening-changes")
    assert "ZZCHALPHA" in section and "Appeared" in section
    assert "ZZCHBETA" in section and "Dropped out" in section
    assert "ZZCHGAMMA" not in section


def test_verdict_moves_come_from_the_quarterly_profile(client):
    html = re.sub(r"\s+", " ",
                  client.get("/changes").get_data(as_text=True))
    section = _section(html, "verdict-changes")
    assert "ZZCHGAMMA" in section
    assert "Insufficient evidence" in section
    assert "Consistent across quarters" in section


def test_dossier_section_uses_the_stored_fingerprints(client):
    html = re.sub(r"\s+", " ",
                  client.get("/changes").get_data(as_text=True))
    section = _section(html, "dossier-changes")
    assert "ZZCHALPHA" in section
    assert "label corpus" in section
    # Identical fingerprints are not a change, however many copies exist.
    assert "ZZCHGAMMA" not in section
    assert "/dossiers/" in section


def test_changes_is_reachable_from_the_navigation(client):
    html = re.sub(r"\s+", " ",
                  client.get("/changes").get_data(as_text=True))
    assert 'aria-current="page">Changes' in html
    assert "no causality" in html.lower()
