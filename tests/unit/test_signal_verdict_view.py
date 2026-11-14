"""Verdict panel wording and the checks measured from signal_scores.

The page must not invent a grade. With the Phase 4 verdict layer the headline
comes from app.services.verdict_service (tested in test_verdict_service.py);
what is pinned here is the quarterly sentence and the two checks the page can
measure from signal_scores alone.
"""
from __future__ import annotations

import pytest

from app.services.signal_service import SignalService
from app.services.verdict_service import _quarterly_sentence

CHECKS = SignalService._robustness_checks


@pytest.mark.parametrize(
    "verdict,phrase",
    [
        ({"verdict": "consistent", "quarters_evaluable": 8,
          "quarters_elevated": 8}, "not carried by one quarter"),
        ({"verdict": "mixed", "quarters_evaluable": 8,
          "quarters_elevated": 5}, "5 of 8"),
        ({"verdict": "elevation_is_new", "quarters_evaluable": 8,
          "quarters_below_background": 6}, "6 of 8"),
        ({"verdict": "insufficient", "quarters_evaluable": 1}, "cannot support"),
    ],
)
def test_quarterly_sentence_states_the_measured_history(verdict, phrase):
    assert phrase in _quarterly_sentence(verdict)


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
    checks = _by_key(CHECKS(_detail()))
    assert checks["screening"]["state"] == "pass"
    assert "PRR ≥ 2" in checks["screening"]["measured"]
    assert "a = 40" in checks["screening"]["measured"]


def test_failed_screen_is_a_review_not_a_pass():
    checks = _by_key(CHECKS(_detail(prr_screen=False)))
    assert checks["screening"]["state"] == "review"
    assert "PRR < 2" in checks["screening"]["measured"]


def test_primary_suspect_disagreement_is_flagged():
    checks = _by_key(CHECKS(
        _detail(sensitivity_counterpart={"prr": 1.4, "prr_screen": False})))
    assert checks["primary_suspect"]["state"] == "review"
    assert "does not screen" in checks["primary_suspect"]["measured"]


def test_missing_counterpart_is_insufficient_not_silent():
    checks = _by_key(CHECKS(_detail(sensitivity_counterpart=None)))
    assert checks["primary_suspect"]["state"] == "insufficient"
    assert "no primary-suspect analysis stored" in checks["primary_suspect"]["measured"]
