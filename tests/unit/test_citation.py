"""The citation block's identifiers and its BibTeX entry.

A published figure is re-checkable only if the block names the exact state it
was measured from, so these pin the three identifiers (figures fingerprint,
corpus release, retrieval date) and the one thing BibTeX is strict about: its
own syntax characters never come from a drug or reaction name.
"""
from __future__ import annotations

import hashlib

from app.services.citation import (
    archive_digest,
    corpus_archives,
    corpus_release,
    dossier_citation,
    signal_citation,
)

CORPUS = {"quarter_first": "2024q1", "quarter_last": "2025q4"}

# A corpus whose archives were recorded: the block must quote both inputs.
ARCHIVED = {
    **CORPUS,
    "quarters": ["2024q1", "2025q4"],
    "archives": [
        {"quarter": "2025q4", "sha256": "b" * 64, "code_revision": "rev-2"},
        {"quarter": "2024q1", "sha256": "a" * 64, "code_revision": "rev-1"},
    ],
}
URL = "https://example.org/signals/1045040"


def test_the_release_names_the_loaded_quarters():
    assert corpus_release(CORPUS) == "FAERS 2024q1\u20132025q4"
    assert corpus_release({}) == "FAERS: no corpus loaded"
    assert corpus_release(None) == "FAERS: no corpus loaded"


def test_the_entry_carries_the_permalink_fingerprint_and_release():
    fingerprint = "a" * 64
    citation = signal_citation(
        drug="DAPAGLIFLOZIN", event="DEATH", signal_id=1045040,
        fingerprint=fingerprint, corpus=CORPUS, url=URL,
        retrieved_on="2026-11-22",
    )

    bibtex = citation["bibtex"]
    assert bibtex.startswith("@misc{pharmasignal_signal_1045040,")
    assert f"figures fingerprint {fingerprint}" in bibtex
    assert f"\\url{{{URL}}}" in bibtex
    assert "2024q1--2025q4" in bibtex          # ASCII in the entry
    assert "2024q1\u20132025q4" in citation["corpus_release"]
    assert citation["retrieved_on"] == "2026-11-22"
    assert "year         = {2026}" in bibtex
    assert bibtex.rstrip().endswith("}")


def test_the_archive_set_has_one_recomputable_digest():
    archives = corpus_archives(ARCHIVED)
    assert [a["quarter"] for a in archives] == ["2024q1", "2025q4"]
    assert archive_digest(archives) == hashlib.sha256(
        f"2024q1:{'a' * 64}\n2025q4:{'b' * 64}".encode()).hexdigest()
    assert archive_digest([]) is None


def test_the_entry_names_the_archives_and_the_code_revision():
    citation = signal_citation(
        drug="DAPAGLIFLOZIN", event="DEATH", signal_id=1045040,
        fingerprint="f" * 64, corpus=ARCHIVED, url=URL,
        retrieved_on="2026-11-22",
    )
    bibtex = citation["bibtex"]
    assert citation["archive_digest"] in bibtex
    assert "(2/2 quarters)" in bibtex
    assert "code revision rev-1, rev-2" in bibtex
    assert citation["archive_coverage"] == "2/2"
    assert citation["code_revisions"] == ["rev-1", "rev-2"]
    # A corpus whose archives were never recorded says so instead of guessing.
    unrecorded = signal_citation(
        drug="D", event="E", signal_id=1, fingerprint="f", corpus=CORPUS,
        url=URL, retrieved_on="2026-11-22",
    )
    assert "corpus archives not recorded" in unrecorded["bibtex"]
    assert unrecorded["archive_digest"] is None


def test_the_screening_mode_is_part_of_the_identity():
    primary = signal_citation(
        drug="D", event="E", signal_id=5, fingerprint="f", corpus=CORPUS,
        url=URL, primary_suspect=True, retrieved_on="2026-11-22",
    )
    assert "primary-suspect analysis" in primary["bibtex"]
    assert "all suspect drugs" not in primary["bibtex"]


def test_the_block_says_what_the_fingerprint_can_be_checked_against():
    """A live hash is stored nowhere; a dossier's is saved with the copy.

    The signal page computes its fingerprint from the stored score row as it
    renders, so nothing a reader could later look up holds that value. The block
    has to say so rather than imply the figures were recorded.
    """
    live = signal_citation(
        drug="D", event="E", signal_id=1, fingerprint="f" * 64, corpus=CORPUS,
        url=URL, retrieved_on="2026-11-22",
    )
    assert live["fingerprint_scope"] == "live"
    assert "(computed at retrieval; not stored)" in live["bibtex"]

    stored = dossier_citation(
        dossier_id=7, drug="D", event="E", fingerprint="f" * 64,
        corpus=CORPUS, url="https://example.org/dossiers/7",
        retrieved_on="2026-11-22",
    )
    assert stored["fingerprint_scope"] == "stored"
    assert "(stored with the dossier)" in stored["bibtex"]

    missing = signal_citation(
        drug="D", event="E", signal_id=1, fingerprint="", corpus=CORPUS,
        url=URL, retrieved_on="2026-11-22",
    )
    assert missing["fingerprint_scope"] == "missing"
    assert "figures fingerprint not computed" in missing["bibtex"]


def test_a_name_cannot_break_the_entry():
    citation = signal_citation(
        drug="A&B_C", event="X{Y}", signal_id=1, fingerprint="",
        corpus=CORPUS, url=URL, retrieved_on="2026-11-22",
    )
    bibtex = citation["bibtex"]
    assert "A B C" in bibtex and "X Y" in bibtex
    assert "A&B" not in bibtex
    assert citation["fingerprint"] == "not computed"


def test_a_dossier_entry_says_when_it_was_checked():
    citation = dossier_citation(
        dossier_id=7, drug="ATORVASTATIN", event="RHABDOMYOLYSIS",
        fingerprint="f" * 64, corpus=CORPUS,
        url="https://example.org/dossiers/7",
        checked_at="2026-11-19T12:00:00+00:00", retrieved_on="2026-11-22",
    )

    assert citation["key"] == "pharmasignal_dossier_7"
    assert citation["bibtex"].startswith("@misc{pharmasignal_dossier_7,")
    assert "verification dossier 7" in citation["bibtex"]
    assert "checked 2026-11-19T12:00:00+00:00" in citation["bibtex"]
    assert citation["checked_at"] == "2026-11-19T12:00:00+00:00"
    assert citation["url"] == "https://example.org/dossiers/7"
