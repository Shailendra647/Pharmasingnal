"""The permalink page renders a stored copy with no database and no script.

The service's stored shape is stubbed here so this pins the page itself: every
figure it prints comes from the copy, the stale state is announced, and the
print view is offered. The permalink has to work for someone who has never
opened the signal page and has no JavaScript running.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from app.api import create_app
from app.services.investigation_service import InvestigationService

SET_ID = "01234567-89ab-cdef-0123-456789abcdef"

REPORT = {
    "drug": "ATORVASTATIN",
    "event": "RHABDOMYOLYSIS",
    "mode": "all",
    "investigation_type": "comprehensive",
    "status": "VERIFIED",
    "metrics": {"case_count": 909, "prr": 9.184887, "ror": 9.298827,
                "chi_square": 5437.78, "screened": True},
    "evidence": {
        "retrieved_chunks_count": 1,
        "citations_count": 1,
        "sections_searched": ["WARNINGS_AND_PRECAUTIONS"],
        "evidence_required": True,
        "evidence_passed": True,
        "label_corpus": "present",
    },
    "summary": (
        "# Pharmacovigilance Signal Investigation: ATORVASTATIN / RHABDOMYOLYSIS\n"
        "\n"
        "## 1. Disproportionality Evidence\n"
        "- **Co-occurring cases (a):** 909\n"
        "\n"
        "## 2. Official FDA Product Label Evidence\n"
        "The event 'RHABDOMYOLYSIS' was identified in official labeling:\n"
        "- WARNINGS_AND_PRECAUTIONS (5.1): \"Myopathy and rhabdomyolysis.\" [Chunk c1]\n"
    ),
    "citations": [{
        "chunk_id": "c1",
        "quoted_span": "Myopathy and rhabdomyolysis.",
        "section": "WARNINGS_AND_PRECAUTIONS",
        "subsection": "5.1",
        "source_url": ("https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/"
                       f"{SET_ID}.xml"),
    }],
    "verification": {
        "passed": True,
        "claims": {"passed": 5, "failed": 0, "total": 5},
        "citations": {"passed": True},
        "causal_guard": {"passed": True},
        "arithmetic": {"passed": True, "reason": None},
    },
    "scientific_disclaimer": "Screening, not causality.",
    "trace": ["plan", "gather_evidence", "synthesize", "verify", "finalize"],
}

FIGURES = {
    "a": 909, "b": 65298, "c": 4134, "d": 2761434, "case_count": 909,
    "prr": 9.184887, "prr_lower": 8.55, "prr_upper": 9.86,
    "ror": 9.298827, "ror_lower": 8.65, "ror_upper": 10.0,
    "chi_square": 5437.78, "background_n": 2831775,
    "drug_case_count": 66207, "event_case_count": 5043,
    "prr_screen": True, "ror_screen": True,
    "quarters_observed": 8, "quarters_screening": 8,
}


def _copy(**overrides):
    base = {
        "id": 7,
        "drug": "ATORVASTATIN",
        "event": "RHABDOMYOLYSIS",
        "mode": "all",
        "investigation_type": "comprehensive",
        "corpus_revision": "rev-1",
        "figures_fingerprint": "figures-1",
        "report_sha256": "report-1",
        "signal_id": 42,
        "status": "VERIFIED",
        "figures": dict(FIGURES),
        "report": dict(REPORT),
        "computed_at": datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc),
        "still_matches": True,
        "live_figures_fingerprint": "figures-1",
        "live_corpus_revision": "rev-1",
    }
    base.update(overrides)
    return base


@pytest.fixture()
def client():
    app = create_app(database_url="postgresql://localhost:5432/pharmasignal_mock")
    app.config["TESTING"] = True
    return app.test_client()


def _render(client, copy, path="/dossiers/7"):
    with patch.object(InvestigationService, "published", return_value=copy), \
         patch("app.api._signal_service") as mock_svc:
        mock_svc.return_value.get_corpus_facts.return_value = {
            "quarter_first": "2024q1", "quarter_last": "2025q4",
            "refreshed_at": None, "cases_current": 100000,
            "screened_pairs": 5000, "quarters": [],
        }
        return client.get(path)


def test_a_saved_copy_renders_its_gates_figures_and_provenance(client):
    response = _render(client, _copy())
    assert response.status_code == 200
    html = " ".join(response.get_data(as_text=True).split())

    assert "verification dossier #7" in html.lower()
    assert "Verified signal dossier" in html
    assert "5/5 Verified" in html
    # The figures printed are the copy's own, both metrics and the 2x2.
    assert "PRR 9.18" in html
    assert "9.18" in html and "65,298" in html and "2,761,434" in html
    # Citations point at the DailyMed page, not the raw SPL endpoint.
    assert f"drugInfo.cfm?setid={SET_ID}" in html
    assert "services/v2/spls" not in html
    # The provenance an auditor quotes.
    for value in ("rev-1", "figures-1", "report-1", "#7"):
        assert value in html, value
    # It is a print view.
    assert "Print / save as PDF" in html
    assert "changed since this copy was computed" not in html


def test_the_cite_block_carries_the_copy_s_own_identifiers(client):
    response = _render(client, _copy())
    html = " ".join(response.get_data(as_text=True).split())

    assert "Cite this page" in html
    assert "Corpus release" in html and "FAERS 2024q1\u20132025q4" in html
    assert "figures-1" in html
    # The copy's own check time, not today's page load.
    assert "2026-11-19T12:00:00+00:00" in html
    assert "@misc{pharmasignal_dossier_7," in html
    assert "checked 2026-11-19T12:00:00+00:00" in html
    assert 'id="copy-bibtex"' in html
    assert re.search(r"retrieved \d{4}-\d{2}-\d{2}", html), html


def test_a_copy_whose_inputs_moved_says_so_and_names_the_failing_gate(client):
    report = dict(REPORT)
    report["status"] = "FLAGGED_WITH_WARNINGS"
    report["verification"] = dict(REPORT["verification"])
    report["verification"]["passed"] = False
    report["verification"]["claims"] = {"passed": 3, "failed": 2, "total": 5}
    report["verification"]["arithmetic"] = {
        "passed": False,
        "reason": "cells disagree: PRR stored 9.18 vs cells 9.1849",
    }

    response = _render(client, _copy(
        status="FLAGGED_WITH_WARNINGS",
        report=report,
        still_matches=False,
        live_figures_fingerprint="figures-2",
    ))
    html = " ".join(response.get_data(as_text=True).split())

    assert "changed since this copy was computed" in html
    assert "Flagged with warnings" in html
    assert "Mismatch" in html
    assert "cells disagree: PRR stored 9.18 vs cells 9.1849" in html
    assert "ds-scorecard__card--fail" in html


def test_an_unknown_copy_is_not_found(client):
    response = _render(client, None, path="/dossiers/999999999")
    assert response.status_code == 404
