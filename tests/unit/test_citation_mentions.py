"""A citation must be on-topic, not merely verbatim.

Retrieval is keyword-based: a chunk is fetched because the reaction appears
somewhere in it, and the synthesizer then quotes one sentence from that chunk.
A sentence about an unrelated warning can therefore be copied exactly and still
pass a verbatim check. The citation gate also requires the quoted sentence to
name the drug — by generic or by the brand name its label uses — or the
reaction.
"""
from __future__ import annotations

import pytest

from app.rag.dailymed_client import brand_names_for
from app.verification.claim_verifier import (
    Citation,
    quote_mentions_term,
    verify_citations,
    verify_investigation_report,
)

CHUNKS = [
    {
        "chunk_id": "labelled",
        "text": "LIPITOR may cause myopathy and rhabdomyolysis. "
                "Acute kidney injury secondary to myoglobinuria has occurred.",
    },
    {
        "chunk_id": "unrelated",
        "text": "Common adverse reactions include diarrhea and nasopharyngitis. "
                "Do not take with grapefruit juice.",
    },
]

SIGNAL_DATA = {
    "drug": "ATORVASTATIN",
    "event": "RHABDOMYOLYSIS",
    "a": 909, "b": 65298, "c": 4134, "d": 2761434,
    "prr": 9.184887535405679,
    "ror": 9.298827667870437,
    "chi_square": 5437.783746056839,
}

DRUG, EVENT = "ATORVASTATIN", "RHABDOMYOLYSIS"


# ---------------------------------------------------------------------------
# the matcher itself
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("term, text", [
    ("RHABDOMYOLYSIS", "a case of Rhabdomyolysis was reported"),
    ("GASTRIC ULCER", "the risk of gastric bleeding and ulcer is raised"),
    ("METFORMIN HYDROCHLORIDE", "metformin should be withheld"),
    ("DEPO-PROVERA", "provera users reported weight gain"),
    ("PAIN", "pain at the injection site"),
])
def test_mentions_are_word_bounded_and_partial(term, text):
    assert quote_mentions_term(text, term) is True


@pytest.mark.parametrize("term, text", [
    ("RHABDOMYOLYSIS", "nasopharyngitis and arthralgia were common"),
    ("GED", "a long word that merely contains the letters"),   # too short to use
    ("", "anything"),
])
def test_non_mentions(term, text):
    assert quote_mentions_term(text, term) is False


def test_mention_is_case_and_punctuation_insensitive():
    assert quote_mentions_term("Rhabdomyolysis (severe).", "RHABDOMYOLYSIS") is True


# ---------------------------------------------------------------------------
# the drug's own label name
# ---------------------------------------------------------------------------
def test_brand_names_come_from_the_ingest_mapping():
    assert brand_names_for("ATORVASTATIN") == ["LIPITOR"]
    assert brand_names_for("  atorvastatin ") == ["LIPITOR"]
    assert brand_names_for("NOT A DRUG") == []
    assert brand_names_for("") == []


def test_quote_naming_only_the_label_brand_passes():
    """A label talks about LIPITOR, not about ATORVASTATIN: the brand is the drug."""
    passed, errors = verify_citations(
        [Citation("labelled", "LIPITOR may cause myopathy")],
        CHUNKS, require_citations=True, drug=DRUG, event=EVENT,
        drug_aliases=["LIPITOR"])
    assert passed is True, errors


def test_without_an_alias_a_brand_only_quote_still_fails():
    """The alias is what admits the brand; nothing else silently widens the gate."""
    passed, errors = verify_citations(
        [Citation("labelled", "LIPITOR may cause myopathy")],
        CHUNKS, drug=DRUG, event=EVENT)
    assert passed is False
    assert "names neither" in errors[0]


def test_another_products_name_is_not_this_drugs_name():
    chunks = CHUNKS + [{"chunk_id": "other", "text": "ZOCOR may cause myopathy."}]
    passed, errors = verify_citations(
        [Citation("other", "ZOCOR may cause myopathy")],
        chunks, drug=DRUG, event=EVENT, drug_aliases=["LIPITOR"])
    assert passed is False
    assert "names neither" in errors[0]
    assert "LIPITOR" in errors[0]


# ---------------------------------------------------------------------------
# the gate
# ---------------------------------------------------------------------------
def test_verbatim_quote_about_this_pair_passes():
    passed, errors = verify_citations(
        [Citation("labelled", "LIPITOR may cause myopathy and rhabdomyolysis.")],
        CHUNKS, require_citations=True, drug=DRUG, event=EVENT)
    assert passed is True, errors


def test_quote_naming_only_the_reaction_passes():
    """The event alone is still enough: brand labelling often omits the generic."""
    passed, errors = verify_citations(
        [Citation("labelled", "myopathy and rhabdomyolysis")],
        CHUNKS, drug=DRUG, event=EVENT)
    assert passed is True, errors


def test_verbatim_quote_about_something_else_fails():
    """The sentence exists in the chunk, but it is not about this pair."""
    passed, errors = verify_citations(
        [Citation("unrelated", "Do not take with grapefruit juice.")],
        CHUNKS, require_citations=True, drug=DRUG, event=EVENT)
    assert passed is False
    assert len(errors) == 1
    assert "names neither" in errors[0]
    assert DRUG in errors[0] and EVENT in errors[0]


def test_mention_check_is_skipped_without_a_pair():
    """Callers that only check spans (no pair in hand) keep the old behaviour."""
    passed, errors = verify_citations(
        [Citation("unrelated", "Do not take with grapefruit juice.")],
        CHUNKS, require_citations=True)
    assert passed is True, errors


def test_unrelated_quote_fails_the_whole_report():
    res = verify_investigation_report(
        claims=[],
        signal_data=SIGNAL_DATA,
        citations=[Citation("unrelated", "Do not take with grapefruit juice.")],
        retrieved_chunks=CHUNKS,
        report_text="Signal investigation for ATORVASTATIN / RHABDOMYOLYSIS.",
        require_label_evidence=True,
        require_claims=False,
    )
    assert res.citation_passed is False
    assert res.passed is False
    assert any("names neither" in e for e in res.citation_errors)


def test_the_report_threads_the_aliases_through():
    res = verify_investigation_report(
        claims=[],
        signal_data=SIGNAL_DATA,
        citations=[Citation("labelled", "LIPITOR may cause myopathy")],
        retrieved_chunks=CHUNKS,
        report_text="Signal investigation for ATORVASTATIN / RHABDOMYOLYSIS.",
        require_label_evidence=True,
        require_claims=False,
        drug_aliases=brand_names_for(DRUG),
    )
    assert res.citation_passed is True, res.citation_errors
