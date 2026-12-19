"""Search covers the corpus vocabulary, not only scored signal pairs.

Regression: `/api/search/drugs` and `/api/search/events` read `signal_scores`
only, so a drug whose reports were loaded but not yet scored answered "no
match" — and one report without a score made the search box look broken.
"""
from __future__ import annotations

import psycopg2
import pytest

from app.repositories import signal_repository as repo

DRUG = "ZZSEARCHDRUG"
EVENT = "ZZSEARCHEVENT"
SCORED_DRUG = "ZZSEARCHSCORED"
SCORED_EVENT = "ZZSEARCHSCOREDEVENT"

# Ranked names: exact, prefix, and contains, each with a different case count
# so the order can only come from the match rank.
EXACT_DRUG = "ZZRANKTARGET"
PREFIX_DRUG = "ZZRANKTARGETX"
CONTAINS_DRUG = "XZZRANKTARGET"


@pytest.fixture()
def search_conn(test_db_url):
    """A current case with a drug and a reaction, and one scored pair only."""
    conn = psycopg2.connect(test_db_url)
    conn.autocommit = False
    _cleanup(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO cases (primaryid, case_id, source_quarter, is_current)
            VALUES (%s, %s, '2099q3', TRUE)
            ON CONFLICT (primaryid) DO NOTHING
            """,
            ("ZZSEARCH1", "ZZSEARCHCASE1"),
        )
        cur.execute(
            """
            INSERT INTO case_drugs (primaryid, case_id, drug_normalized, role)
            VALUES (%s, %s, %s, 'PS')
            """,
            ("ZZSEARCH1", "ZZSEARCHCASE1", DRUG),
        )
        cur.execute(
            """
            INSERT INTO case_events (primaryid, case_id, event_term)
            VALUES (%s, %s, %s)
            """,
            ("ZZSEARCH1", "ZZSEARCHCASE1", EVENT),
        )
        # A scored pair with no case rows: the union must still offer it.
        cur.execute(
            """
            INSERT INTO signal_scores (drug, event, period, a, b, c, d,
                                       case_count, primary_suspect_mode)
            VALUES (%s, %s, 'all', 7, 0, 0, 0, 7, FALSE)
            """,
            (SCORED_DRUG, SCORED_EVENT),
        )
    conn.commit()
    yield conn
    _cleanup(conn)
    conn.close()


def _cleanup(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM signal_scores WHERE drug LIKE 'ZZSEARCH%' OR event LIKE 'ZZSEARCH%'"
        )
        cur.execute("DELETE FROM case_events WHERE primaryid = 'ZZSEARCH1'")
        cur.execute("DELETE FROM case_drugs WHERE primaryid = 'ZZSEARCH1'")
        cur.execute("DELETE FROM cases WHERE primaryid = 'ZZSEARCH1'")
    conn.commit()


def test_search_drug_finds_loaded_term_without_a_score(search_conn):
    items = repo.search_drugs(search_conn, "ZZSEARCHDR", limit=10)
    row = next(item for item in items if item["drug"] == DRUG)
    assert row["signal_count"] == 0
    assert row["max_cases"] == 0


def test_search_event_finds_loaded_term_without_a_score(search_conn):
    items = repo.search_events(search_conn, "ZZSEARCHEV", limit=10)
    row = next(item for item in items if item["event"] == EVENT)
    assert row["signal_count"] == 0
    assert row["max_cases"] == 0


def test_search_drug_keeps_scored_only_terms_and_counts(search_conn):
    items = repo.search_drugs(search_conn, "ZZSEARCHSCORED", limit=10)
    row = next(item for item in items if item["drug"] == SCORED_DRUG)
    assert row["signal_count"] == 1
    assert row["max_cases"] == 7


def test_search_event_keeps_scored_only_terms_and_counts(search_conn):
    items = repo.search_events(search_conn, "ZZSEARCHSCOREDEVENT", limit=10)
    row = next(item for item in items if item["event"] == SCORED_EVENT)
    assert row["signal_count"] == 1
    assert row["max_cases"] == 7


@pytest.fixture()
def ranked_conn(test_db_url):
    """Three matching drugs: exact and prefix unscored, contains scored big."""
    conn = psycopg2.connect(test_db_url)
    conn.autocommit = False
    _cleanup_ranked(conn)
    with conn.cursor() as cur:
        for primaryid, name in (("ZZRANK1", EXACT_DRUG),
                                ("ZZRANK2", PREFIX_DRUG),
                                ("ZZRANK3", CONTAINS_DRUG)):
            cur.execute(
                """
                INSERT INTO cases (primaryid, case_id, source_quarter, is_current)
                VALUES (%s, %s, '2099q4', TRUE)
                """,
                (primaryid, f"ZZRANKCASE-{primaryid}"),
            )
            cur.execute(
                """
                INSERT INTO case_drugs (primaryid, case_id, drug_normalized, role)
                VALUES (%s, %s, %s, 'PS')
                """,
                (primaryid, f"ZZRANKCASE-{primaryid}", name),
            )
        cur.execute(
            """
            INSERT INTO signal_scores (drug, event, period, a, b, c, d,
                                       case_count, primary_suspect_mode)
            VALUES (%s, 'ZZRANKEVENT', 'all', 500, 0, 0, 0, 500, FALSE)
            """,
            (CONTAINS_DRUG,),
        )
    conn.commit()
    yield conn
    _cleanup_ranked(conn)
    conn.close()


def _cleanup_ranked(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM signal_scores WHERE drug LIKE '%ZZRANKTARGET%'")
        cur.execute("DELETE FROM case_drugs WHERE primaryid LIKE 'ZZRANK%'")
        cur.execute("DELETE FROM cases WHERE primaryid LIKE 'ZZRANK%'")
    conn.commit()


def test_search_drug_ranks_exact_then_prefix_then_contains(ranked_conn):
    """An unscored real drug must not lose to a scored term that contains it."""
    items = repo.search_drugs(ranked_conn, EXACT_DRUG, limit=3)
    names = [item["drug"] for item in items]
    assert names == [EXACT_DRUG, PREFIX_DRUG, CONTAINS_DRUG]
    assert items[0]["max_cases"] == 0       # unscored, still first
    assert items[2]["max_cases"] == 500     # most cases, still last


def test_search_drug_treats_wildcards_as_characters(ranked_conn):
    """A typed '%' is a character, not a pattern that matches everything."""
    items = repo.search_drugs(ranked_conn, "%", limit=50)
    assert all("%" in item["drug"] for item in items)
    assert EXACT_DRUG not in [item["drug"] for item in items]
