"""Serious-outcome counts on the drug and event pages read the outcomes table.

Regression guard for the OUTC pipeline: the pages report DE/LT/HO only, count
distinct reports once per code, and ignore the other codes the file carries.
"""
from __future__ import annotations

import psycopg2
import pytest

from app.repositories import signal_repository as repo

DRUG = "ZZOUTCDRUG"
EVENT = "ZZOUTCEVENT"


@pytest.fixture()
def outcomes_conn(test_db_url):
    conn = psycopg2.connect(test_db_url)
    conn.autocommit = False
    _cleanup(conn)
    with conn.cursor() as cur:
        for pid in ("ZZOUTC1", "ZZOUTC2", "ZZOUTC3"):
            cur.execute(
                """
                INSERT INTO cases (primaryid, case_id, source_quarter, is_current)
                VALUES (%s, %s, '2098q1', TRUE)
                """,
                (pid, f"ZZOUTCCASE-{pid}"),
            )
            cur.execute(
                """
                INSERT INTO case_drugs (primaryid, case_id, drug_normalized, role)
                VALUES (%s, %s, %s, 'PS')
                """,
                (pid, f"ZZOUTCCASE-{pid}", DRUG),
            )
            cur.execute(
                """
                INSERT INTO case_events (primaryid, case_id, event_term)
                VALUES (%s, %s, %s)
                """,
                (pid, f"ZZOUTCCASE-{pid}", EVENT),
            )
        cur.execute(
            """
            INSERT INTO outcomes (primaryid, case_id, outcome_code) VALUES
                ('ZZOUTC1', 'ZZOUTCCASE-ZZOUTC1', 'DE'),
                ('ZZOUTC1', 'ZZOUTCCASE-ZZOUTC1', 'HO'),
                ('ZZOUTC2', 'ZZOUTCCASE-ZZOUTC2', 'HO'),
                ('ZZOUTC3', 'ZZOUTCCASE-ZZOUTC3', 'DS')
            """
        )
    conn.commit()
    yield conn
    _cleanup(conn)
    conn.close()


def _cleanup(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM outcomes WHERE primaryid LIKE 'ZZOUTC%'")
        cur.execute("DELETE FROM case_events WHERE primaryid LIKE 'ZZOUTC%'")
        cur.execute("DELETE FROM case_drugs WHERE primaryid LIKE 'ZZOUTC%'")
        cur.execute("DELETE FROM cases WHERE primaryid LIKE 'ZZOUTC%'")
    conn.commit()


def test_drug_profile_counts_only_serious_codes(outcomes_conn):
    profile = repo.get_drug_profile(outcomes_conn, DRUG.lower())

    assert profile["serious_outcome_counts"] == {"DE": 1, "LT": 0, "HO": 2}
    assert profile["serious_outcomes_total"] == 3


def test_event_profile_counts_only_serious_codes(outcomes_conn):
    profile = repo.get_event_profile(outcomes_conn, EVENT.lower())

    assert profile["serious_outcome_counts"] == {"DE": 1, "LT": 0, "HO": 2}
