"""Unit regression tests for combination-drug and MedDRA event routing (Phase 1).

Tests that drugs with slashes (e.g. 'ACETAMINOPHEN/CODEINE') and MedDRA events
with slashes (e.g. 'APPLICATION SITE ERYTHEMA/PRURITUS') correctly route through
the Flask application using the <path:...> converter instead of returning a 404.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.api import create_app
from app.api.protection import mint_pair_token


@pytest.fixture
def client():
    app = create_app(database_url="postgresql://localhost:5432/pharmasignal_mock")
    app.config["TESTING"] = True
    return app.test_client()


def test_api_drug_route_with_slashes(client):
    """GET /api/drugs/<path:drug> must match combination drugs containing slashes."""
    fake_profile = {
        "drug": "ACETAMINOPHEN/CODEINE",
        "total_cases": 150,
        "screened_signals_count": 2,
        "roles": [{"role": "PS", "cases": 120}],
        "sex_distribution": [{"sex": "F", "cases": 90}],
        "age_distribution": [{"age_group": "45-64 Middle", "cases": 90}],
        "top_signals": [],
        "quarterly_trend": [],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_drug_profile.return_value = (fake_profile, 200)

        # Direct slash in URL
        res = client.get("/api/drugs/ACETAMINOPHEN/CODEINE")
        assert res.status_code == 200
        mock_svc.get_drug_profile.assert_called_with("ACETAMINOPHEN/CODEINE")
        data = res.get_json()
        assert data["drug"] == "ACETAMINOPHEN/CODEINE"
        assert data["total_cases"] == 150


def test_api_event_route_with_slashes(client):
    """GET /api/events/<path:event> must match MedDRA terms containing slashes."""
    fake_profile = {
        "event": "APPLICATION SITE ERYTHEMA/PRURITUS",
        "total_cases": 80,
        "sex_distribution": [{"sex": "F", "cases": 50}],
        "age_distribution": [{"age_group": "18-44 Adult", "cases": 50}],
        "top_drugs": [],
        "quarterly_trend": [],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_event_profile.return_value = (fake_profile, 200)

        res = client.get("/api/events/APPLICATION SITE ERYTHEMA/PRURITUS")
        assert res.status_code == 200
        mock_svc.get_event_profile.assert_called_with("APPLICATION SITE ERYTHEMA/PRURITUS")
        data = res.get_json()
        assert data["event"] == "APPLICATION SITE ERYTHEMA/PRURITUS"


def test_pages_drug_route_with_slashes(client):
    """GET /drugs/<path:drug> must render the drug_detail template for combination drugs."""
    fake_profile = {
        "drug": "ALBUTEROL/IPRATROPIUM",
        "total_cases": 240,
        "screened_signals_count": 5,
        "roles": [{"role": "PS", "cases": 200}],
        "sex_distribution": [{"sex": "M", "cases": 130}],
        "age_distribution": [{"age_group": "65+ Senior", "cases": 130}],
        "top_signals": [],
        "quarterly_trend": [],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_drug_profile.return_value = (fake_profile, 200)
        # Phase 3.2: the profile page also reads the corpus colophon and one
        # page of screened reactions.
        mock_svc.get_corpus_facts.return_value = {
            "cases_current": 5,
            "quarters": ["2024q1", "2024q2"],
            "quarter_first": "2024q1",
            "quarter_last": "2024q2",
            "refreshed_at": None,
            "pairs": 10,
            "screened_pairs": 4,
        }
        mock_svc.get_drug_reactions.return_value = {
            "rows": [],
            "total": 0,
            "page": 1,
            "page_size": 25,
            "pages": 1,
            "min_cases": 3,
            "sort_by": "a",
            "order": "desc",
            "include_admin_terms": False,
        }

        res = client.get("/drugs/ALBUTEROL/IPRATROPIUM")
        assert res.status_code == 200
        assert b"ALBUTEROL/IPRATROPIUM" in res.data
        mock_svc.get_drug_profile.assert_called_with("ALBUTEROL/IPRATROPIUM")


def test_pages_event_route_with_slashes(client):
    """GET /events/<path:event> must render the event_detail template for slashed events."""
    fake_profile = {
        "event": "NAUSEA/VOMITING",
        "total_cases": 450,
        "sex_distribution": [{"sex": "F", "cases": 300}],
        "age_distribution": [{"age_group": "18-44 Adult", "cases": 300}],
        "top_drugs": [],
        "quarterly_trend": [],
    }

    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_event_profile.return_value = (fake_profile, 200)

        res = client.get("/events/NAUSEA/VOMITING")
        assert res.status_code == 200
        assert b"NAUSEA/VOMITING" in res.data
        mock_svc.get_event_profile.assert_called_with("NAUSEA/VOMITING")


def test_drug_not_found_returns_404(client):
    """Non-existent drug properly returns 404 for both API and pages."""
    with patch("app.api._signal_service") as mock_svc_factory:
        mock_svc = mock_svc_factory.return_value
        mock_svc.get_drug_profile.return_value = (
            {"status": "error", "message": "Drug not found"},
            404,
        )

        res_api = client.get("/api/drugs/NONEXISTENT/DRUG")
        assert res_api.status_code == 404
        assert res_api.get_json()["status"] == "error"

        res_page = client.get("/drugs/NONEXISTENT/DRUG")
        assert res_page.status_code == 404


def test_security_headers_and_cors(client):
    """Verify security headers on all responses and CORS on /api/* endpoints."""
    # API endpoint should have security headers + CORS
    res_api = client.get("/api/focus-drugs")
    assert res_api.status_code == 200
    assert res_api.headers.get("X-Content-Type-Options") == "nosniff"
    assert res_api.headers.get("X-Frame-Options") == "DENY"
    assert res_api.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert res_api.headers.get("Access-Control-Allow-Origin") == "*"

    # Credentialed routes are not readable from another origin: a pair token or
    # the admin key must not turn this app into a cross-origin executor.
    for gated in ("/api/investigate", "/api/admin/refresh"):
        res_gated = client.get(gated)
        assert "Access-Control-Allow-Origin" not in res_gated.headers, gated
        assert "Access-Control-Allow-Methods" not in res_gated.headers, gated
        assert "Access-Control-Allow-Headers" not in res_gated.headers, gated

    # Pages endpoint should have security headers without API CORS
    res_page = client.get("/dashboard")
    assert res_page.headers.get("X-Content-Type-Options") == "nosniff"
    assert res_page.headers.get("X-Frame-Options") == "DENY"
    assert "Access-Control-Allow-Origin" not in res_page.headers


def test_api_investigate_validation_and_execution(client):
    """Verify /api/investigate validation and workflow execution."""
    # Missing parameters -> 400
    res_missing = client.get("/api/investigate")
    assert res_missing.status_code == 400
    assert "Missing 'drug'" in res_missing.get_json()["message"]

    res_missing_event = client.get("/api/investigate?drug=ATORVASTATIN")
    assert res_missing_event.status_code == 400
    assert "Missing 'event'" in res_missing_event.get_json()["message"]

    fake_report = {
        "drug": "ATORVASTATIN",
        "event": "RHABDOMYOLYSIS",
        "status": "VERIFIED",
        "metrics": {"case_count": 50, "prr": 3.5},
        "evidence": {"retrieved_chunks_count": 5},
    }

    with patch("app.repositories.pool.get_pooled_connection") as mock_conn_fn, \
         patch("app.agents.investigation.InvestigationWorkflow.run", return_value=fake_report) as mock_run:
        mock_conn = MagicMock()
        mock_conn_fn.return_value = mock_conn

        # GET request. The route requires a page token minted for the pair
        # (or the admin key); see tests/unit/test_investigate_protection.py.
        res_get = client.get(
            "/api/investigate?drug=ATORVASTATIN&event=RHABDOMYOLYSIS",
            headers={"X-Investigation-Token":
                     mint_pair_token("ATORVASTATIN", "RHABDOMYOLYSIS")},
        )
        assert res_get.status_code == 200
        data_get = res_get.get_json()
        assert data_get["drug"] == "ATORVASTATIN"
        assert data_get["status"] == "VERIFIED"
        mock_run.assert_called_with(
            drug="ATORVASTATIN",
            event="RHABDOMYOLYSIS",
            mode="all",
            investigation_type="comprehensive",
        )

        # POST request
        res_post = client.post(
            "/api/investigate",
            headers={"X-Investigation-Token":
                     mint_pair_token("SERTRALINE", "SEROTONIN SYNDROME")},
            json={
                "drug": "SERTRALINE",
                "event": "SEROTONIN SYNDROME",
                "mode": "primary_suspect",
                "investigation_type": "numeric_only",
            },
        )
        assert res_post.status_code == 200
        mock_run.assert_called_with(
            drug="SERTRALINE",
            event="SEROTONIN SYNDROME",
            mode="primary_suspect",
            investigation_type="numeric_only",
        )


# ---------------------------------------------------------------------------
# Status codes the client sees for requests that never reach a view.
# ---------------------------------------------------------------------------


def test_wrong_method_is_405_not_500(client):
    """A POST to a GET-only route is the client's mistake, not a server error.

    The catch-all `Exception` error handler registered for `_handle_500` also
    matched Werkzeug's HTTPException, so every 405 (and 400/413) was answered
    as a 500 and logged with a stack trace. `_handle_http_exception` is more
    specific in the MRO and must keep the original status and the Allow header.
    """
    res_page = client.post("/signals")
    assert res_page.status_code == 405
    assert "GET" in res_page.headers.get("Allow", "")
    assert b"500" not in res_page.data

    res_api = client.put("/api/signals")
    assert res_api.status_code == 405
    assert "GET" in res_api.headers.get("Allow", "")
    assert res_api.get_json()["status"] == "error"

    # A missing route still uses the dedicated 404 handler.
    assert client.get("/does-not-exist").status_code == 404


def test_oversized_body_is_413_not_buffered(client):
    """The request body is bounded before any view parses it.

    /api/investigate parses JSON before it checks the token, so without a cap
    an unauthenticated client could make the worker buffer an arbitrarily
    large body. Flask answers 413 past MAX_CONTENT_LENGTH; the API path must
    answer JSON rather than Werkzeug's HTML page.
    """
    oversized = {"drug": "ATORVASTATIN", "event": "RHABDOMYOLYSIS",
                 "pad": "x" * (128 * 1024)}
    res = client.post("/api/investigate", json=oversized)
    assert res.status_code == 413
    assert res.get_json()["status"] == "error"

    # A route that exists but does not accept the method is rejected by the
    # router before the body is read; that status must stay 405, not 413 or 500.
    res_page = client.post("/signals", data=b"x" * (128 * 1024))
    assert res_page.status_code == 405

