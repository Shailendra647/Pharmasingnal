"""The investigation panel's arithmetic gate: the row against its own 2x2.

The numeric gate compares the report's printed figures with the stored row;
this one asks whether the row itself follows from the cells beside it, which is
the only way a wrong row can be caught. The comparison is exact, so a fixture
holding a rounded row is a fixture bug.
"""
from __future__ import annotations

from app.statistics.disproportionality import Table2x2, compute
from app.verification.claim_verifier import (
    Citation,
    StructuredClaim,
    verify_arithmetic,
    verify_investigation_report,
)

CELLS = {"a": 909, "b": 65298, "c": 4134, "d": 2761434}
STAT = compute(Table2x2(**CELLS))
ROW = {
    "drug": "ATORVASTATIN",
    "event": "RHABDOMYOLYSIS",
    **CELLS,
    "prr": STAT.prr,
    "ror": STAT.ror,
    "chi_square": STAT.chi_square,
}


def test_passes_for_a_row_the_method_produced():
    assert verify_arithmetic(ROW) == {"passed": True, "reason": None}


def test_a_row_rounded_to_display_precision_fails():
    """Close is not the same row: rounding is how drift hides."""
    check = verify_arithmetic(dict(ROW, prr=9.18))
    assert check["passed"] is False
    assert "PRR stored 9.18 vs cells 9.1849" in check["reason"]


def test_fails_when_chi_square_disagrees():
    check = verify_arithmetic(dict(ROW, chi_square=1.0))
    assert check["passed"] is False
    assert check["reason"] == "cells disagree: chi-square stored 1 vs cells 5437.7837"


def test_fails_when_a_cell_disagrees_with_the_statistics():
    check = verify_arithmetic(dict(ROW, a=500))
    assert check["passed"] is False
    assert check["reason"].count(" vs cells ") == 3


def test_fails_when_a_stored_statistic_is_missing_but_computable():
    check = verify_arithmetic(dict(ROW, prr=None))
    assert check["passed"] is False
    assert "PRR stored — vs cells 9.1849" in check["reason"]


def test_none_on_both_sides_is_agreement():
    stat = compute(Table2x2(0, 10, 0, 20))
    assert stat.chi_square is None  # degenerate marginal, nothing to compute
    check = verify_arithmetic({"a": 0, "b": 10, "c": 0, "d": 20,
                               "prr": stat.prr, "ror": stat.ror,
                               "chi_square": None})
    assert check["passed"] is True, check["reason"]


def test_fails_when_a_cell_is_missing():
    row = dict(ROW)
    row.pop("d")
    check = verify_arithmetic(row)
    assert check["passed"] is False
    assert check["reason"] == "2x2 cells missing: d"


def test_fails_without_a_row():
    check = verify_arithmetic(None)
    assert check["passed"] is False
    assert check["reason"] == "no signal row to check"


def test_report_carries_the_check_and_fails_with_it():
    res = verify_investigation_report(
        claims=[StructuredClaim("ATORVASTATIN", "RHABDOMYOLYSIS", "case_count", 909)],
        signal_data=dict(ROW, prr=7.5),
        citations=[Citation(chunk_id="c1",
                            quoted_span="LIPITOR may cause myopathy and rhabdomyolysis.")],
        retrieved_chunks=[{
            "chunk_id": "c1",
            "text": "LIPITOR may cause myopathy and rhabdomyolysis. "
                    "Acute kidney injury has occurred.",
        }],
        report_text="PRR was 7.5 in this corpus.",
    )
    assert res.arithmetic["passed"] is False
    assert res.passed is False
    assert res.summary()["arithmetic"]["passed"] is False
