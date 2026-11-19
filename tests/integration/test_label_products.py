"""The name a label records for itself reaches the citation gate.

Ingest already knows what the label calls itself (the resolver's product title,
or the SPL's own title); `label_products` keeps it and `brand_names_for` reads
it. These run against settings.test_database_url() and clean up after
themselves.
"""
from __future__ import annotations

from pathlib import Path

import psycopg2
import pytest

from app.rag.dailymed_client import brand_names_for
from app.repositories import doc_repository
from app.verification.claim_verifier import Citation, verify_citations
from tests.conftest import require_database

DRUG = "RUXITESTMAB"
BRAND = "RUXIENCE"
SET_ID = "ruxience-test-setid"
EVENT = "ANAPHYLAXIS"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "spl" / "complete_spl.xml"

# Names the brand and nothing else: no generic, no reaction term, so the alias
# is the only thing that can admit it.
CHUNKS = [{
    "chunk_id": "rux-1",
    "text": f"{BRAND} may cause hypotension. Monitor the patient.",
}]
QUOTE = f"{BRAND} may cause hypotension."


def _cleanup(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM label_products WHERE drug = %s", (DRUG,))
        cur.execute("DELETE FROM doc_chunks WHERE drug = %s", (DRUG,))
    conn.commit()


@pytest.fixture()
def conn(test_db_url):
    try:
        connection = psycopg2.connect(test_db_url)
    except psycopg2.OperationalError:
        require_database("Test database not reachable; skipping label product tests")
    _cleanup(connection)
    yield connection
    _cleanup(connection)
    connection.close()


def test_ingest_records_the_product_name_it_was_given(conn):
    from scripts.ingest_labels import ingest_label

    title = f"{BRAND} (RITUXIMAB-TVVZ) INJECTION"
    ingest_label(conn, DRUG, FIXTURE.read_text(encoding="utf-8"),
                 product_name=BRAND, spl_title=title)

    assert doc_repository.product_name_for(conn, DRUG) == BRAND
    assert brand_names_for(DRUG, conn) == [BRAND]

    with conn.cursor() as cur:
        cur.execute(
            "SELECT set_id, spl_title FROM label_products WHERE drug = %s",
            (DRUG,),
        )
        set_id, spl_title = cur.fetchone()
    assert set_id
    # The title the name was derived from is kept as provenance.
    assert spl_title == title


def test_a_brand_only_quote_passes_once_the_name_is_recorded(conn):
    """The alias is the only thing that admits the brand: it is not silent."""
    before, errors = verify_citations(
        [Citation("rux-1", QUOTE)],
        CHUNKS, require_citations=True, drug=DRUG, event=EVENT)
    assert before is False, "the generic drug name and the reaction are absent"
    assert "names neither" in errors[0]

    doc_repository.record_label_product(
        conn, drug=DRUG, set_id=SET_ID, product_name=BRAND)

    passed, errors = verify_citations(
        [Citation("rux-1", QUOTE)],
        CHUNKS, require_citations=True, drug=DRUG, event=EVENT,
        drug_aliases=brand_names_for(DRUG, conn))
    assert passed is True, errors


def test_a_generic_led_label_name_is_not_used_as_an_alias(conn):
    """A salt form is not a brand, and would match unrelated warnings."""
    doc_repository.record_label_product(
        conn, drug=DRUG, set_id=SET_ID, product_name=f"{DRUG} SODIUM")
    assert brand_names_for(DRUG, conn) == []


def test_the_recorded_name_is_read_from_the_database_not_invented(conn):
    # No row, no alias: the gate is unchanged for a drug that never ingested.
    assert brand_names_for(DRUG, conn) == []


def test_reingesting_a_label_replaces_the_recorded_name(conn):
    doc_repository.record_label_product(
        conn, drug=DRUG, set_id="old-set", product_name="OLD BRAND")
    doc_repository.record_label_product(
        conn, drug=DRUG, set_id=SET_ID, product_name=BRAND)

    assert brand_names_for(DRUG, conn) == [BRAND]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM label_products WHERE drug = %s", (DRUG,))
        assert cur.fetchone()[0] == 1
