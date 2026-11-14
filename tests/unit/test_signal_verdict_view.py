"""Verdict labels and check states for the signal page (Phase 3.3).

The page must not invent a grade. These tests pin the mapping from
qprofile's verdict kinds to the four verdict badges and from the measurable
checks to pass / review / insufficient.
"""
from __future__ import annotations

import pytest

from app.services.signal_service import SignalService, _verdict_view

CHECKS = SignalService._signal_checks


@pytest.mark.parametrize(
    "kind,label,modifier",
    [
        ("consistent", "Consistent across quarters", "consistent"),
        ("mixed", "Mixed across quarters", "review"),
        ("elevation_is_new", "Elevation is recent", "review"),
        ("insufficient", "Insufficient quarterly history", "insufficient"),
    ],
)
def test_verdict_kind_maps_to_one_badge(kind, label, modifier):
    view = _verdict_view({"verdict": kind, "quarters_evaluable": 8,
                          "quarters_elevated": 5, "quarters_below_background": 2}, 8)
    assert view["label"] == label
    assert view["modifier"] == modifier
    assert view["sentence"]


def test_unknown_verdict_kind_falls_back_to_insufficient():
    view = _verdict_view({"verdict": "something_new"}, 3)
    assert view["modifier"] == "insufficient"


def _detail(**overrides):
    detail = {
        "a": 40,
        "prr_screen": True,
        "ror_screen": True,
        "chi_square": 12.5,
        "sensitivity_counterpart": {"prr": 2.4, "prr_screen": True},
    }
    detail.update(overrides)
    return detail


def _by_key(checks):
    return {check["key"]: check for check in checks}


def test_screening_check_reports_both_rules_and_the_case_floor():
    checks = _by_key(CHECKS(_detail(), {"verdict": "consistent"}, []))
    assert checks["screening"]["state"] == "pass"
    assert "PRR ≥ 2" in checks["screening"]["measured"]
    assert "a = 40" in checks["screening"]["measured"]


def test_failed_screen_is_a_review_not_a_pass():
    checks = _by_key(CHECKS(_detail(prr_screen=False), {"verdict": "mixed"}, []))
    assert checks["screening"]["state"] == "review"
    assert "PRR < 2" in checks["screening"]["measured"]


def test_primary_suspect_disagreement_is_flagged():
    checks = _by_key(CHECKS(
        _detail(sensitivity_counterpart={"prr": 1.4, "prr_screen": False}),
        {"verdict": "mixed"}, [],
    ))
    assert checks["primary_suspect"]["state"] == "review"
    assert "does not screen" in checks["primary_suspect"]["measured"]


def test_missing_counterpart_is_insufficient_not_silent():
    checks = _by_key(CHECKS(_detail(sensitivity_counterpart=None),
                            {"verdict": "mixed"}, []))
    assert checks["primary_suspect"]["state"] == "insufficient"
    assert "no primary-suspect analysis stored" in checks["primary_suspect"]["measured"]


@pytest.mark.parametrize(
    "kind,state",
    [("consistent", "pass"), ("mixed", "review"),
     ("elevation_is_new", "review"), ("insufficient", "insufficient")],
)
def test_quarterly_check_state_follows_the_verdict(kind, state):
    checks = _by_key(CHECKS(_detail(), {"verdict": kind, "quarters_evaluable": 8,
                                        "quarters_elevated": 6}, []))
    assert checks["quarterly_consistency"]["state"] == state
