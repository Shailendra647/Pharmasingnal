"""Unit regression tests for demographic counting and profiling in signal_repository (Phase 1).

Tests that cases reporting multiple drug formulations (multiple case_drugs rows
with the same primaryid) or multiple reaction occurrences do NOT inflate or
double-count sex or age demographics.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.repositories.signal_repository import (
    _classify_age,
    get_drug_profile,
    get_event_profile,
)


def test_classify_age_buckets():
    """Verify standard age categorization boundaries."""
    assert _classify_age(None) == "Unknown"
    assert _classify_age(0.0) == "<18 Pediatric"
    assert _classify_age(17.9) == "<18 Pediatric"
    assert _classify_age(18.0) == "18-44 Adult"
    assert _classify_age(30.0) == "18-44 Adult"
    assert _classify_age(44.0) == "18-44 Adult"
    assert _classify_age(44.1) == "45-64 Middle"
    assert _classify_age(64.0) == "45-64 Middle"
    assert _classify_age(64.1) == "65+ Senior"
    assert _classify_age(85.0) == "65+ Senior"


def test_drug_profile_demographic_no_double_counting():
    """Regression test: multi-row case_drugs must count demographics once per primaryid."""
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur

    # Patient P1 has 3 entries for ATORVASTATIN (e.g. multiple doses/routes):
    # 2 as PS, 1 as SS. Male, age 55.
    # Patient P2 has 1 entry: Female, age 25.
    # Patient P3 has 2 entries: Unknown sex, age 70.
    cur.fetchall.side_effect = [
        # Query 1: case_drugs + cases scan
        [
            ("P1", "PS", "M", 55.0, "2024q1"),
            ("P1", "PS", "M", 55.0, "2024q1"),
            ("P1", "SS", "M", 55.0, "2024q1"),
            ("P2", "PS", "F", 25.0, "2024q1"),
            ("P3", "C", "UNKNOWN", 70.0, "2024q2"),
            ("P3", "C", "UNKNOWN", 70.0, "2024q2"),
        ],
        # Query 2: top signals from signal_scores
        [{"signal_id": 1, "event": "RHABDOMYOLYSIS", "a": 5, "prr": 3.2}],
    ]
    cur.fetchone.return_value = {"screened_count": 1}

    profile = get_drug_profile(conn, "ATORVASTATIN")
    assert profile is not None
    assert profile["drug"] == "ATORVASTATIN"

    # Total unique cases must be 3 (P1, P2, P3), NOT 6 rows!
    assert profile["total_cases"] == 3

    # Sex demographics must sum EXACTLY to total_cases (3)
    sex_dist = {item["sex"]: item["cases"] for item in profile["sex_distribution"]}
    assert sum(sex_dist.values()) == 3
    assert sex_dist.get("M") == 1  # P1 counted once, not 3 times!
    assert sex_dist.get("F") == 1  # P2 counted once
    assert sex_dist.get("UNKNOWN") == 1  # P3 counted once, not 2 times!

    # Age demographics must sum EXACTLY to total_cases (3)
    age_dist = {item["age_group"]: item["cases"] for item in profile["age_distribution"]}
    assert sum(age_dist.values()) == 3
    assert age_dist.get("45-64 Middle") == 1  # P1 (55) counted once
    assert age_dist.get("18-44 Adult") == 1   # P2 (25) counted once
    assert age_dist.get("65+ Senior") == 1    # P3 (70) counted once

    # Roles: P1 is in PS and SS; P2 is in PS; P3 is in C
    role_dist = {item["role"]: item["cases"] for item in profile["roles"]}
    assert role_dist.get("PS") == 2  # P1, P2
    assert role_dist.get("SS") == 1  # P1
    assert role_dist.get("C") == 1   # P3


def test_event_profile_demographic_no_double_counting():
    """Regression test: multi-row case_events must count demographics once per primaryid."""
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur

    # Patient P1 reported RHABDOMYOLYSIS twice (e.g. multiple reaction codes).
    # Patient P2 reported once.
    cur.fetchall.side_effect = [
        # Query 1: case_events + cases scan
        [
            ("P1", "M", 60.0, "2024q1"),
            ("P1", "M", 60.0, "2024q1"),
            ("P2", "F", 16.0, "2024q2"),
        ],
        # Query 2: top implicated drugs
        [{"signal_id": 10, "drug": "SIMVASTATIN", "a": 12}],
    ]

    profile = get_event_profile(conn, "RHABDOMYOLYSIS")
    assert profile is not None
    assert profile["event"] == "RHABDOMYOLYSIS"

    # Total cases must be 2, NOT 3
    assert profile["total_cases"] == 2

    # Sex demographics must sum to 2
    sex_dist = {item["sex"]: item["cases"] for item in profile["sex_distribution"]}
    assert sum(sex_dist.values()) == 2
    assert sex_dist.get("M") == 1  # P1 counted once
    assert sex_dist.get("F") == 1  # P2 counted once

    # Age demographics must sum to 2
    age_dist = {item["age_group"]: item["cases"] for item in profile["age_distribution"]}
    assert sum(age_dist.values()) == 2
    assert age_dist.get("45-64 Middle") == 1   # P1 (60)
    assert age_dist.get("<18 Pediatric") == 1  # P2 (16)


def test_profiles_return_none_when_empty():
    """Empty query results return None for non-existent drug or event."""
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    cur.fetchall.return_value = []

    assert get_drug_profile(conn, "NON_EXISTENT_DRUG") is None
    assert get_event_profile(conn, "NON_EXISTENT_EVENT") is None

