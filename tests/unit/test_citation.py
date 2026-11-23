"""The citation block's identifiers and its BibTeX entry.

A published figure is re-checkable only if the block names the exact state it
was measured from, so these pin the three identifiers (figures fingerprint,
corpus release, retrieval date) and the one thing BibTeX is strict about: its
own syntax characters never come from a drug or reaction name.
"""
from __future__ import annotations

from app.services.citation import (
    corpus_release,
    dossier_citation,
    signal_citation,
)

CORPUS = {"quarter_first": "2024q1", "quarter_last": "2025q4"}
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


def test_the_screening_mode_is_part_of_the_identity():
    primary = signal_citation(
        drug="D", event="E", signal_id=5, fingerprint="f", corpus=CORPUS,
        url=URL, primary_suspect=True, retrieved_on="2026-11-22",
    )
    assert "primary-suspect analysis" in primary["bibtex"]
    assert "all suspect drugs" not in primary["bibtex"]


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
