"""A stored dossier is served only for the inputs it was computed from.

Runs against settings.test_database_url(). The pair used here is unique to
these tests and is removed afterwards, so the rest of the suite's fixtures are
untouched.
"""
from __future__ import annotations

import re

import psycopg2
import pytest

from app.config import settings
from app.rag.spl_parser import DocChunk
from app.repositories import doc_repository
from app.services.investigation_service import InvestigationService
from tests.conftest import require_database

DRUG = "DOSSIERTESTDRUG"
EVENT = "RHABDOMYOLYSIS"
SET_ID = "dossier-test-setid"

# Cells and statistics that close arithmetically (the same row the other
# investigation fixtures use), so the workflow's gates genuinely pass.
SIGNAL = {
    "a": 909, "b": 65298, "c": 4134, "d": 2761434,
    "prr": 9.184887535405679, "prr_lower": 8.55, "prr_upper": 9.86,
    "ror": 9.298827667870437, "ror_lower": 8.65, "ror_upper": 10.0,
    "chi_square": 5437.783746056839,
}


def _chunk(text: str = "DOSSIERTESTDRUG may cause myopathy and rhabdomyolysis.") -> DocChunk:
    return DocChunk(
        chunk_id=f"{SET_ID}_001",
        drug=DRUG,
        doc_type="SPL_LABEL",
        section="WARNINGS_AND_PRECAUTIONS",
        subsection="5.1 Myopathy and Rhabdomyolysis",
        text=text,
        source_url="https://dailymed.nlm.nih.gov/test",
        document_date="2024-04-15",
        chunk_index=1,
        metadata={"set_id": SET_ID},
    )


def _cleanup(conn) -> None:
    with conn.cursor() as cur:
        for table in ("investigation_dossier_copies", "label_products",
                      "doc_chunks", "signal_scores", "signal_quarterly"):
            cur.execute(f"DELETE FROM {table} WHERE drug = %s", (DRUG,))
    conn.commit()


@pytest.fixture()
def pair(test_db_url):
    conn = psycopg2.connect(test_db_url)
    _cleanup(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO signal_scores (
                drug, event, period, a, b, c, d, case_count,
                prr, prr_lower, prr_upper, ror, ror_lower, ror_upper,
                chi_square, prr_screen, ror_screen, background_n,
                drug_case_count, event_case_count, primary_suspect_mode
            ) VALUES (
                %(drug)s, %(event)s, 'all', %(a)s, %(b)s, %(c)s, %(d)s, %(a)s,
                %(prr)s, %(prr_lower)s, %(prr_upper)s,
                %(ror)s, %(ror_lower)s, %(ror_upper)s,
                %(chi_square)s, TRUE, TRUE, 2831775, 66207, 5043, FALSE
            );
            """,
            {"drug": DRUG, "event": EVENT, **SIGNAL},
        )
        cur.execute(
            """
            INSERT INTO signal_quarterly (
                drug, event, quarter, a, background_n, primary_suspect_mode
            ) VALUES (%s, %s, '2024q1', 110, 350000, FALSE);
            """,
            (DRUG, EVENT),
        )
    conn.commit()
    doc_repository.replace_label_chunks(conn, DRUG, SET_ID, [_chunk()])
    yield conn
    _cleanup(conn)
    conn.close()


@pytest.fixture()
def service() -> InvestigationService:
    return InvestigationService(settings.test_database_url())


def test_a_computed_dossier_is_then_served_from_storage(pair, service):
    computed = service.compute(DRUG, EVENT)
    assert computed.source == "computed"
    assert computed.report["status"] == "VERIFIED"
    # The row against its own cells passed, so the dossier is not flagged.
    assert computed.report["verification"]["arithmetic"] == {
        "passed": True, "reason": None}

    stored = service.stored(DRUG, EVENT)
    assert stored is not None
    assert stored.source == "stored"
    assert stored.report["metrics"] == computed.report["metrics"]
    assert stored.report["verification"] == computed.report["verification"]
    assert stored.corpus_revision == computed.corpus_revision

    payload = stored.payload()
    assert payload["drug"] == DRUG
    assert payload["dossier"]["source"] == "stored"
    assert payload["dossier"]["corpus_revision"] == stored.corpus_revision
    assert payload["dossier"]["computed_at"]


def test_reingesting_the_label_makes_the_stored_dossier_stale(pair, service):
    assert service.compute(DRUG, EVENT).source == "computed"
    assert service.stored(DRUG, EVENT) is not None

    doc_repository.replace_label_chunks(
        pair, DRUG, SET_ID,
        [_chunk("DOSSIERTESTDRUG may cause myopathy, rhabdomyolysis and liver injury.")],
    )

    assert service.stored(DRUG, EVENT) is None


def test_a_rerecorded_label_product_name_makes_the_stored_dossier_stale(pair, service):
    """The product name is a verification input, so it invalidates a dossier."""
    assert service.compute(DRUG, EVENT).source == "computed"
    assert service.stored(DRUG, EVENT) is not None

    doc_repository.record_label_product(
        pair, drug=DRUG, set_id=SET_ID, product_name="DOSSIERTESTBRAND")

    assert service.stored(DRUG, EVENT) is None


def test_a_recomputed_score_makes_the_stored_dossier_stale(pair, service):
    assert service.compute(DRUG, EVENT).source == "computed"
    assert service.stored(DRUG, EVENT) is not None

    with pair.cursor() as cur:
        cur.execute(
            "UPDATE signal_scores SET prr = prr * 1.01 "
            "WHERE drug = %s AND event = %s AND period = 'all' "
            "AND primary_suspect_mode = FALSE",
            (DRUG, EVENT),
        )
    pair.commit()

    assert service.stored(DRUG, EVENT) is None


def test_the_sweep_computes_once_then_leaves_a_current_dossier_alone(pair, service):
    first = service.precompute(modes=("all",), limit=5, drug=DRUG)
    assert first["candidates"] == 1
    assert first["computed"] == 1
    assert first["failed"] == 0
    assert service.stored(DRUG, EVENT) is not None

    second = service.precompute(modes=("all",), limit=5, drug=DRUG)
    assert second["computed"] == 0
    assert second["fresh"] == 1
    assert second["failed"] == 0


def test_the_route_computes_once_then_serves_from_storage(pair, service):
    """The panel's endpoint: a miss computes and stores, a hit reads storage."""
    from app.api import create_app
    from app.api.protection import mint_pair_token

    app = create_app(database_url=settings.test_database_url())
    client = app.test_client()
    token = {"X-Investigation-Token": mint_pair_token(DRUG, EVENT)}
    url = f"/api/investigate?drug={DRUG}&event={EVENT}"

    first = client.get(url, headers=token)
    assert first.status_code == 200
    assert first.get_json()["dossier"]["source"] == "computed"
    assert first.get_json()["status"] == "VERIFIED"
    assert service.stored(DRUG, EVENT) is not None

    second = client.get(url, headers=token)
    assert second.status_code == 200
    assert second.get_json()["dossier"]["source"] == "stored"
    assert second.get_json()["metrics"] == first.get_json()["metrics"]
    assert second.get_json()["verification"] == first.get_json()["verification"]


# ---------------------------------------------------------------------------
# persisted copies: the permalink that outlives the tab
# ---------------------------------------------------------------------------
def _client():
    from app.api import create_app

    app = create_app(database_url=settings.test_database_url())
    app.config["TESTING"] = True
    return app.test_client()


def _page(client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    return re.sub(r"\s+", " ", response.get_data(as_text=True))


def test_computing_a_dossier_keeps_a_copy_with_a_permalink(pair, service):
    dossier = service.compute(DRUG, EVENT)

    assert dossier.copy_id is not None
    assert dossier.permalink == f"/dossiers/{dossier.copy_id}"
    payload = dossier.payload()
    assert payload["dossier"]["id"] == dossier.copy_id
    assert payload["dossier"]["permalink"] == dossier.permalink

    # A later read is served that same copy, so the panel hands out the
    # permalink of the run that was actually checked.
    stored = service.stored(DRUG, EVENT)
    assert stored is not None and stored.copy_id == dossier.copy_id


def test_the_permalink_renders_the_stored_copy(pair, service):
    """The share promise: the page stands on its own, from the stored copy."""
    dossier = service.compute(DRUG, EVENT)

    html = _page(_client(), dossier.permalink)

    assert f"verification dossier #{dossier.copy_id}" in html.lower()
    assert "Verified signal dossier" in html
    # Every figure comes from the stored copy, not from a recomputation.
    assert "9.18" in html          # PRR
    assert "65,298" in html         # b
    assert "2,761,434" in html      # d
    assert "Still matches the live score row and label corpus" in html
    # This page's fingerprint is a saved value, not a live recomputation.
    assert "Saved with this dossier" in html
    # It is meant to be printed or saved as a PDF.
    assert "Print / save as PDF" in html
    assert dossier.permalink in html
    # The provenance an auditor quotes.
    assert dossier.report["verification"]["claims"]["total"] == 5
    assert "5/5 Verified" in html


def test_a_permalink_keeps_its_own_figures_when_the_pair_is_recomputed(pair, service):
    first = service.compute(DRUG, EVENT)
    before = service.published(first.copy_id)
    assert before["still_matches"] is True

    with pair.cursor() as cur:
        cur.execute(
            "UPDATE signal_scores SET prr = prr * 1.01 "
            "WHERE drug = %s AND event = %s AND period = 'all' "
            "AND primary_suspect_mode = FALSE",
            (DRUG, EVENT),
        )
    pair.commit()

    second = service.compute(DRUG, EVENT)
    assert second.copy_id != first.copy_id

    after = service.published(first.copy_id)
    assert after["report"] == before["report"]
    assert after["figures"] == before["figures"]
    assert after["still_matches"] is False

    html = _page(_client(), first.permalink)
    assert "changed since this copy was computed" in html
    assert "9.18" in html


def test_recomputing_the_same_inputs_reuses_the_same_permalink(pair, service):
    """Identity is the content, so a repeat sweep cannot mint a second link."""
    first = service.compute(DRUG, EVENT)
    second = service.compute(DRUG, EVENT)
    assert second.copy_id == first.copy_id

    with pair.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM investigation_dossier_copies WHERE drug = %s",
            (DRUG,),
        )
        assert cur.fetchone()[0] == 1


def test_an_unknown_permalink_is_a_404():
    assert _client().get("/dossiers/999999999").status_code == 404


def test_the_two_dossier_types_are_stored_under_separate_keys(pair, service):
    service.compute(DRUG, EVENT, "all", "comprehensive")
    service.compute(DRUG, EVENT, "all", "numeric_only")

    comprehensive = service.stored(DRUG, EVENT, "all", "comprehensive")
    numeric_only = service.stored(DRUG, EVENT, "all", "numeric_only")
    assert comprehensive is not None and numeric_only is not None
    assert comprehensive.report["evidence"]["evidence_required"] is True
    assert numeric_only.report["evidence"]["evidence_required"] is False
