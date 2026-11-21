"""Masking rules for the 2x2 case drilldown.

The report identifiers and exact ages must never reach the page, and two
reports that share an identifier prefix and suffix must still be
distinguishable, so these are pinned directly.
"""
from __future__ import annotations

from app.services import case_drilldown as drill


def test_identifier_keeps_only_a_head_tail_and_a_stable_digest():
    masked = drill.mask_reference("AA1001")
    assert masked.startswith("AA•••01·")
    assert "AA1001" not in masked
    assert masked == drill.mask_reference("AA1001")
    assert masked != drill.mask_reference("AA1002")


def test_short_or_missing_identifiers_are_masked_whole():
    assert drill.mask_reference(None) == "—"
    assert drill.mask_reference("") == "—"
    assert drill.mask_reference("1234") == "••••"


def test_age_is_reduced_to_a_band():
    assert drill.age_band(None) == "not recorded"
    assert drill.age_band(17) == "<18"
    assert drill.age_band(18) == "18–44"
    assert drill.age_band(44) == "18–44"
    assert drill.age_band(62) == "45–64"
    assert drill.age_band(65) == "65+"


def test_present_never_returns_the_exact_age_or_identifier():
    row = drill.present({
        "case_id": "BB2002", "source_quarter": "2099Q3", "age_years": 71.5,
        "sex": "F", "country": "US", "reporter_type": "MD", "roles": "SUS",
    })
    assert row["age_band"] == "65+"
    assert "71.5" not in str(row)
    assert "BB2002" not in str(row)
    assert row["sex"] == "Female"
    assert row["roles"] == "SUS"


def test_missing_demographics_are_reported_as_missing():
    row = drill.present({"case_id": "", "source_quarter": "2099Q3",
                         "age_years": None, "sex": None, "country": None,
                         "reporter_type": None, "roles": None})
    assert row["age_band"] == "not recorded"
    assert row["sex"] == "not recorded"
    assert row["country"] == "—"
    assert row["roles"] is None
