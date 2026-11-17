"""Unit regression tests for modern frontend UX enhancements.

Verifies:
1. Universal Command Palette (Cmd+K) presence on ds_base.html
2. AI Agentic Investigation & Verification UI on signal.html
3. Modernized Reaction Profile on event_detail.html
4. Modernized Ingestion Data Quality Audit on data_quality.html
5. Modernized Dashboard overview on dashboard.html
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from app.api import create_app


@pytest.fixture
def client():
    app = create_app(database_url="postgresql://localhost:5432/pharmasignal_mock")
    app.config["TESTING"] = True
    return app.test_client()


def test_command_palette_present_on_home(client):
    """Home page must render the Command Palette trigger and dialog modal."""
    fake_corpus = {
        "cases_current": 2831775,
        "quarter_first": "2024q1",
        "quarter_last": "2025q4",
        "quarters": ["2024q1", "2024q2", "2024q3", "2024q4", "2025q1", "2025q2", "2025q3", "2025q4"],
        "refreshed_at": None,
        "screened_pairs": 1040362,
    }
    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_corpus_facts.return_value = fake_corpus

        res = client.get("/")
        assert res.status_code == 200
        html = res.get_data(as_text=True)

        assert 'id="command-trigger"' in html
        assert 'id="command-dialog"' in html
        assert 'id="command-input"' in html
        assert 'ds-command.js' in html


def test_signal_page_contains_ai_investigation_panel(client):
    """Signal detail page must include the AI agent investigation dossier container and script."""
    fake_signal = {
        "signal_id": 42,
        "drug": "ATORVASTATIN",
        "event": "RHABDOMYOLYSIS",
        "period": "2024q1–2025q4",
        "primary_suspect_mode": False,
        "a": 120,
        "b": 1000,
        "c": 50,
        "d": 50000,
        "prr": 3.45,
        "prr_lower": 2.8,
        "prr_upper": 4.2,
        "ror": 3.6,
        "ror_lower": 2.9,
        "ror_upper": 4.5,
        "chi_square": 85.4,
        "prr_screen": True,
        "ror_screen": True,
        "background_n": 51170,
        "quarters_screening": 8,
        "quarters_observed": 8,
        "continuity_corrected": True,
        "quarters": ["2024q1", "2024q2"],
        "series_cases": [60, 60],
        "series_prr": [3.4, 3.5],
        "forest_rows": [],
        "co_events": [],
        "verdict_view": {
            "modifier": "consistent",
            "label": "Consistent across quarters",
            "sentence": "Elevated across all quarters.",
        },
        "checks": [
            {"label": "Quarterly consistency", "state": "pass", "measured": "8/8 quarters"},
            {"label": "Screening rules", "state": "pass", "measured": "PRR 3.45 ≥ 2"},
            {"label": "Primary-suspect robustness", "state": "pass", "measured": "PRR 3.8"},
        ],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_signal_page.return_value = (fake_signal, 200)
        mock_svc.get_corpus_facts.return_value = {
            "quarter_first": "2024q1",
            "quarter_last": "2025q4",
            "refreshed_at": None,
            "cases_current": 100000,
            "screened_pairs": 5000,
        }

        res = client.get("/signals/42")
        assert res.status_code == 200
        html = res.get_data(as_text=True)

        # AI investigation container
        assert 'id="ai-investigation"' in html
        assert 'data-drug="ATORVASTATIN"' in html
        assert 'data-event="RHABDOMYOLYSIS"' in html
        assert 'id="btn-run-investigation"' in html
        assert 'id="investigation-mode"' in html
        assert 'ds-investigation.js' in html


def test_event_profile_page_modernized(client):
    """Event detail page must extend ds_base and render demographics and implicated drugs."""
    fake_profile = {
        "event": "RHABDOMYOLYSIS",
        "total_cases": 1500,
        "top_drugs": [
            {
                "drug": "ATORVASTATIN",
                "a": 120,
                "prr": 3.45,
                "ror": 3.6,
                "chi_square": 85.4,
                "prr_screen": True,
                "signal_id": 42,
            }
        ],
        "age_distribution": [{"age_group": "65+ Elderly", "cases": 800, "pct": 53.3}],
        "sex_distribution": [{"sex": "M", "cases": 900, "pct": 60.0}],
        "quarterly_trend": [{"quarter": "2024q1", "cases": 350}],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_event_profile.return_value = (fake_profile, 200)
        mock_svc.get_corpus_facts.return_value = {
            "quarter_first": "2024q1",
            "quarter_last": "2025q4",
            "refreshed_at": None,
            "cases_current": 2000000,
            "screened_pairs": 500000,
        }

        res = client.get("/events/RHABDOMYOLYSIS")
        assert res.status_code == 200
        html = res.get_data(as_text=True)

        assert "MedDRA Preferred Term" in html
        assert "RHABDOMYOLYSIS" in html
        assert "ATORVASTATIN" in html
        assert "Patient Demographics" in html
        assert "65+ Elderly" in html
        assert "Top Disproportionately Implicated Drugs" in html


def test_data_quality_page_modernized(client):
    """Data quality page must extend ds_base, include pipeline verified badge and invariants."""
    fake_audit = {
        "generated_at": "2026-10-10T14:32:00Z",
        "generated_display": "10 Oct 2026 14:32",
        "scope": "All loaded quarters",
        "run": {
            "run_id": 14,
            "quarters": ["2024q1", "2024q2"],
            "generated_at": "2026-10-10T14:30:00Z",
            "generated_display": "10 Oct 2026 14:30",
        },
        "totals": {
            "demo_raw_rows": 100000,
            "demo_accepted_rows": 98000,
            "demo_rejected_rows": 2000,
            "drug_raw_rows": 400000,
            "drug_accepted_rows": 390000,
            "duplicate_drug_rows": 10000,
            "reac_raw_rows": 300000,
            "reac_accepted_rows": 295000,
            "duplicate_event_rows": 5000,
            "cases_current": 95000,
            "cases_stale": 3000,
            "ages_missing": 12000,
            "ages_missing_pct": 12.6,
            "ages_unparseable": 40,
            "sexes_missing": 8000,
            "sexes_missing_pct": 8.4,
            "distinct_drugs": 2400,
            "distinct_events": 6800,
        },
        "invariants": [
            {"label": "Deduplication invariant", "key": "dedup_case_id", "ok": True, "measured": 95000, "expected": 95000},
            {"label": "No orphan rows", "key": "no_orphan_rows", "ok": True, "measured": 0, "expected": 0},
        ],
        "quarters": [
            {
                "quarter": "2024q1",
                "case_rows": 50000,
                "current_versions": 48000,
                "age_missing": 6000,
                "age_missing_pct": 12.5,
                "sex_missing": 4000,
                "sex_missing_pct": 8.3,
            }
        ],
        "notes": ["Sample ingestion notes."],
        "error": None,
    }

    with patch("app.api._system_service") as mock_sys_factory, \
         patch("app.api._signal_service") as mock_sig_factory:
        mock_sys = mock_sys_factory.return_value
        mock_sys.data_quality.return_value = ({"status": "ok", "audit": fake_audit}, 200)

        mock_sig = mock_sig_factory.return_value
        mock_sig.get_corpus_facts.return_value = {
            "quarter_first": "2024q1",
            "quarter_last": "2024q2",
            "refreshed_at": None,
            "cases_current": 95000,
            "screened_pairs": 12000,
        }

        res = client.get("/data-quality")
        assert res.status_code == 200
        html = res.get_data(as_text=True)

        assert "PIPELINE VERIFIED" in html
        assert "Run #14" in html
        assert "2024q1" in html
        assert "Deduplication invariant" in html


def test_dashboard_page_modernized(client):
    """Dashboard page must extend ds_base, include total pairs and scoping text."""
    fake_stats = {
        "cases_count": 2831775,
        "quarters": ["2024q1", "2024q2"],
        "total_pairs": 1040362,
        "distinct_drugs": 3500,
        "distinct_events": 8200,
        "corpus_distinct_drugs": 12000,
        "screened_prr_count": 42000,
        "primary_suspect_screened": 18000,
        "focus_drugs": [
            {
                "drug": "DUPIXENT",
                "screened_pairs": 302,
                "total_pairs": 5000,
                "max_cases": 450,
                "top_signal": {"event": "CONDITION AGGRAVATED", "prr": 2.85, "a": 120},
            }
        ],
        "prominent_signals": [
            {
                "signal_id": 1,
                "drug": "DUPIXENT",
                "event": "CONDITION AGGRAVATED",
                "a": 120,
                "prr": 2.85,
                "ror": 2.92,
                "chi_square": 140.2,
            }
        ],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_dashboard_stats.return_value = fake_stats
        mock_svc.get_corpus_facts.return_value = {
            "quarter_first": "2024q1",
            "quarter_last": "2024q2",
            "refreshed_at": None,
            "cases_current": 2831775,
            "screened_pairs": 1040362,
        }

        res = client.get("/dashboard")
        assert res.status_code == 200
        html = res.get_data(as_text=True)

        assert "1,040,362" in html
        assert "drugs with" in html
        assert "Corpus Surveillance Metrics" in html
        assert "DUPIXENT" in html
        assert "CONDITION AGGRAVATED" in html
