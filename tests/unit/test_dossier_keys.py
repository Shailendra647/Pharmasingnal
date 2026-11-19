"""What a stored dossier is valid for, and what it may never hide.

The route serves a stored investigation report instead of recomputing it, so
the key and the two input fingerprints are the only thing between a reader and
a stale number: a changed figure or a re-ingested label has to read as a miss.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.repositories.dossier_repository import (
    FINGERPRINT_COLUMNS,
    figures_fingerprint,
    normalize_investigation_type,
    normalize_mode,
)
from app.services.investigation_service import Dossier

ROW = {
    "a": 909, "b": 65298, "c": 4134, "d": 2761434, "case_count": 909,
    "prr": 9.184887535405679, "prr_lower": 8.55, "prr_upper": 9.86,
    "ror": 9.298827667870437, "ror_lower": 8.65, "ror_upper": 10.0,
    "chi_square": 5437.783746056839,
    "background_n": 2831775, "drug_case_count": 66207,
    "event_case_count": 5043, "prr_screen": True, "ror_screen": True,
    "quarters_observed": 8, "quarters_screening": 8,
}


def test_fingerprint_covers_every_stored_figure_and_is_stable():
    assert figures_fingerprint(ROW) == figures_fingerprint(dict(ROW))
    assert len(figures_fingerprint(ROW)) == 64
    # One fingerprint per column in the list: the definition lives in one place.
    assert FINGERPRINT_COLUMNS[0] == "a"
    assert "quarters_screening" in FINGERPRINT_COLUMNS


@pytest.mark.parametrize("column,value", [
    ("prr", ROW["prr"] + 0.01),
    ("a", 910),
    ("chi_square", None),
    ("prr_screen", False),
    ("background_n", ROW["background_n"] + 1),
])
def test_a_changed_figure_moves_the_fingerprint(column, value):
    assert figures_fingerprint({**ROW, column: value}) != figures_fingerprint(ROW)


def test_the_fingerprint_ignores_values_the_report_does_not_print():
    """A new signal_id or timestamp alone must not throw a dossier away."""
    bumped = {**ROW, "signal_id": 7, "created_at": "2026-01-01T00:00:00+00:00"}
    assert figures_fingerprint(bumped) == figures_fingerprint(ROW)


def test_an_absent_row_has_no_fingerprint():
    # "" can never equal a stored fingerprint, so it reads as a miss.
    assert figures_fingerprint(None) == ""
    assert figures_fingerprint({}) == ""


@pytest.mark.parametrize("raw,expected", [
    ("all", "all"),
    ("primary_suspect", "primary_suspect"),
    ("primary-suspect", "primary_suspect"),
    ("PS", "primary_suspect"),
    (None, "all"),
])
def test_every_mode_spelling_shares_one_key(raw, expected):
    assert normalize_mode(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("comprehensive", "comprehensive"),
    ("numeric_only", "numeric_only"),
    ("numeric-only", "numeric_only"),
    ("something else", "comprehensive"),
])
def test_an_unknown_dossier_type_folds_like_the_workflow(raw, expected):
    # The workflow turns label evidence off only for numeric_only; an unknown
    # value must therefore key as comprehensive, not invent a third kind.
    assert normalize_investigation_type(raw) == expected


def test_payload_states_provenance_without_touching_the_report():
    report = {"drug": "ATORVASTATIN", "status": "VERIFIED"}
    dossier = Dossier(
        report=report,
        computed_at=datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc),
        corpus_revision="rev-1",
        source="stored",
    )
    payload = dossier.payload()
    assert payload["status"] == "VERIFIED"
    assert payload["dossier"] == {
        "source": "stored",
        "computed_at": "2026-11-19T12:00:00+00:00",
        "corpus_revision": "rev-1",
        "id": None,
        "permalink": None,
    }
    assert "dossier" not in report


def test_payload_without_a_timestamp_says_so():
    payload = Dossier(report={"status": "VERIFIED"}, source="computed").payload()
    assert payload["dossier"] == {
        "source": "computed",
        "computed_at": None,
        "corpus_revision": "",
        "id": None,
        "permalink": None,
    }


def test_a_persisted_copy_is_addressable_by_its_id():
    dossier = Dossier(report={"status": "VERIFIED"}, copy_id=12)
    assert dossier.permalink == "/dossiers/12"
    # The panel links to `permalink`, so it has to travel with the payload.
    payload = dossier.payload()
    assert payload["dossier"]["id"] == 12
    assert payload["dossier"]["permalink"] == "/dossiers/12"


def test_a_dossier_that_could_not_be_kept_offers_no_link():
    # A failed copy write costs the reader a permalink, never the answer.
    assert Dossier(report={"status": "VERIFIED"}, copy_id=None).permalink is None
