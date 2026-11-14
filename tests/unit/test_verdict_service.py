"""Verdict service: one headline, from the modules that own the numbers.

These tests replace the database with a canned augmentation (single-event
counts, enrichment probe, label reference) so every priority path and every
label state can be exercised in milliseconds. The statistics themselves are
tested in their own modules; what is pinned here is the mapping — which flag
wins, what the sentence says, and that each check carries its measurement.
"""
from __future__ import annotations

import pytest

from app.statistics import confounding
from app.services.verdict_service import (
    VERDICT_PRIORITY,
    VerdictService,
    label_status,
)

QUARTERS = ["2024q1", "2024q2", "2024q3", "2024q4",
            "2025q1", "2025q2", "2025q3", "2025q4"]


def _series(rows: list[tuple[int, int]]) -> list[dict]:
    """(a, drug_cases) per quarter, quarter-ascending."""
    return [
        {"quarter": q, "a": a, "drug_cases": drug_cases,
         "event_cases": 500, "population_cases": 50_000, "prr": 3.0}
        for q, (a, drug_cases) in zip(QUARTERS, rows)
    ]


def _quiet_series() -> list[dict]:
    return _series([(10, 200)] * 8)


def _probe(flagged: bool = False, reasons: list[str] | None = None,
           coevent: float | None = 1.0,
           treatment_failure: float | None = 1.0) -> confounding.ProbeScore:
    return confounding.ProbeScore(
        drug="D", event="E", case_count=10, prr=3.0,
        pair_cases=10, drug_cases=100,
        coevent=confounding.Enrichment(0.2, 0.2, coevent, 2, 20),
        treatment_failure=confounding.Enrichment(0.1, 0.1, treatment_failure, 1, 10),
        flagged=flagged, reasons=list(reasons or []),
    )


REFERENCE = {
    "label_pairs": {("D", "LISTEDEVENT")},
    "indication_pairs": {("D", "TREATEDDISEASE")},
    "drug_vocabulary": {"D"},
    "source": "SIDER 4.1",
    "directory": "/tmp/reference",
}


def _service(probe: confounding.ProbeScore | None = None,
             singles: dict | None = None,
             reference: dict | None = REFERENCE) -> VerdictService:
    service = VerdictService(reference_dir="/does-not-exist")
    canned = {"singles": singles or {}, "probe": probe or _probe(),
              "reference": reference}
    service._augment = lambda *a, **k: canned
    return service


def _verdict(service: VerdictService, *, event: str = "E",
             series: list[dict] | None = None,
             quarterly: dict | None = None) -> dict:
    detail = {"drug": "D", "event": event, "a": 10, "prr": 3.0}
    return service.verdict_for_pair(
        None, detail, series or _quiet_series(),
        quarterly or {"verdict": "consistent", "quarters_evaluable": 8,
                      "quarters_elevated": 8, "quarters_below_background": 0},
    )


def _by_key(conclusions: list[dict]) -> dict:
    return {c["key"]: c for c in conclusions}


# ---------------------------------------------------------------------------
# headline priority
# ---------------------------------------------------------------------------
def test_quiet_pair_reads_consistent_across_quarters():
    verdict = _verdict(_service())
    assert verdict["headline"]["key"] == "consistent"
    assert verdict["headline"]["modifier"] == "consistent"
    assert verdict["headline"]["label"] == "Consistent across quarters"


def test_bulk_burst_is_a_reporting_artifact():
    """The DAPAGLIFLOZIN/DEATH pattern: 2,300 of 2,371 cases in one quarter."""
    series = _series([(30, 300)] * 7 + [(2371, 2400)])
    singles = {q: {"single_event_cases": 20, "pair_cases": 30} for q in QUARTERS[:-1]}
    singles["2025q4"] = {"single_event_cases": 2300, "pair_cases": 2371}
    verdict = _verdict(_service(singles=singles), series=series)
    assert verdict["headline"]["key"] == "artifact"
    assert verdict["headline"]["modifier"] == "artifact"
    assert "bulk submission burst" in verdict["headline"]["sentence"]
    burst = _by_key(verdict["conclusions"])["burst"]
    assert burst["state"] == "review"
    assert burst["metrics"]["single_event_share"] == pytest.approx(0.97, abs=0.01)


def test_artifact_outranks_confounding_and_a_consistent_history():
    """Priority 1 beats priority 4 and 6."""
    series = _series([(30, 300)] * 7 + [(2371, 2400)])
    singles = {q: {"single_event_cases": 10, "pair_cases": 30}
               for q in QUARTERS[:-1]}
    singles["2025q4"] = {"single_event_cases": 2000, "pair_cases": 2371}
    probe = _probe(flagged=True, reasons=["co-event enrichment 4.0x: 40% vs 10%"])
    verdict = _verdict(_service(probe=probe, singles=singles), series=series)
    assert verdict["headline"]["key"] == "artifact"
    assert _by_key(verdict["conclusions"])["confounding"]["state"] == "review"


def test_notoriety_ramp_reads_as_reporting_driven_magnitude():
    """The DEPO-PROVERA/MENINGIOMA pattern: within-drug share climbs."""
    series = _series([(2, 100), (3, 100), (4, 100), (8, 100),
                      (16, 100), (30, 100), (55, 100), (73, 100)])
    verdict = _verdict(_service(), series=series)
    assert verdict["headline"]["key"] == "reporting_pattern"
    assert verdict["headline"]["modifier"] == "review"
    assert "reporting-regime shift" in verdict["headline"]["sentence"]


def test_utilisation_term_is_not_an_adverse_event():
    verdict = _verdict(_service(), event="OFF LABEL USE")
    assert verdict["headline"]["key"] == "non_adverse_term"
    assert "utilisation" in verdict["headline"]["sentence"]
    assert _by_key(verdict["conclusions"])["non_adverse_term"]["state"] == "review"


def test_disease_flare_term_is_its_own_verdict():
    verdict = _verdict(_service(), event="CONDITION AGGRAVATED")
    assert verdict["headline"]["key"] == "non_adverse_term"
    assert "disease-flare" in verdict["headline"]["sentence"]


def test_enrichment_flag_reads_as_possibly_confounded():
    probe = _probe(flagged=True,
                   reasons=["co-event enrichment 2.25x: 75% of pair cases vs 33%"])
    verdict = _verdict(_service(probe=probe))
    assert verdict["headline"]["key"] == "confounded"
    assert "co-event enrichment" in verdict["headline"]["sentence"]
    confounding_check = _by_key(verdict["conclusions"])["confounding"]
    assert confounding_check["state"] == "review"
    assert confounding_check["thresholds"] == {"min_enrichment": 1.5,
                                                "min_share": 0.10}


def test_recent_elevation_and_insufficient_history_keep_their_wording():
    recent = _verdict(_service(), quarterly={
        "verdict": "elevation_is_new", "quarters_evaluable": 8,
        "quarters_elevated": 1, "quarters_below_background": 7})
    assert recent["headline"]["label"] == "Elevation is recent"
    assert "7 of 8 quarters" in recent["headline"]["sentence"]

    thin = _verdict(_service(), quarterly={
        "verdict": "insufficient", "quarters_evaluable": 1,
        "quarters_elevated": 0, "quarters_below_background": 0})
    assert thin["headline"]["key"] == "insufficient"
    assert thin["headline"]["modifier"] == "insufficient"


def test_every_conclusion_carries_its_measurement():
    verdict = _verdict(_service())
    conclusions = _by_key(verdict["conclusions"])
    assert set(conclusions) == {"burst", "notoriety", "non_adverse_term",
                                "confounding", "label", "quarterly"}
    for key, conclusion in conclusions.items():
        assert conclusion["measured"], key
    assert verdict["priority"] == list(VERDICT_PRIORITY)
    # the panel gets one row per conclusion, in the same order
    assert [c["key"] for c in verdict["checks"]] == [
        "burst", "notoriety", "non_adverse_term", "confounding", "label",
        "quarterly"]


# ---------------------------------------------------------------------------
# label status
# ---------------------------------------------------------------------------
def test_listed_and_unlisted_pairs_say_which_they_are():
    listed = label_status("D", "LISTEDEVENT", REFERENCE)
    assert listed["state"] == "listed"
    assert "listed in SIDER label data" in listed["measured"]

    unlisted = label_status("D", "SOMETHINGELSE", REFERENCE)
    assert unlisted["state"] == "not_listed"
    assert "not listed in SIDER label data" in unlisted["measured"]
    assert "unknown" in unlisted["sentence"]


def test_drug_outside_the_reference_vocabulary_is_not_a_missing_label():
    status = label_status("NOTSIDERDRUG", "E", REFERENCE)
    assert status["state"] == "drug_not_in_reference"
    assert status["measured"] == "drug not in SIDER vocabulary — cannot judge"


def test_missing_reference_says_so_instead_of_guessing():
    status = label_status("D", "E", None)
    assert status["state"] == "reference_missing"
    assert "cannot be judged" in status["sentence"]


def test_label_check_state_maps_from_the_reference_answer():
    verdict = _verdict(_service(), event="SOMETHINGELSE")
    label = _by_key(verdict["conclusions"])["label"]
    assert label["state"] == "review"
    assert verdict["reference"] == "SIDER"

    missing = _verdict(_service(reference=None))
    assert _by_key(missing["conclusions"])["label"]["state"] == "insufficient"
    assert missing["reference"] == "not installed"
