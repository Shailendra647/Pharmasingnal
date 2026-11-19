"""The label's own product name is what makes a brand-only quote evidence.

DailyMed titles mix the product name, a dosage form, the actives and a
packager. Only the leading name may become an alias: a dosage form or a
packager in the alias list would match almost any sentence in any label, which
is precisely the false acceptance the citation gate exists to stop.
"""
from __future__ import annotations

import pytest

from app.rag.dailymed_client import brand_names_for, product_name_from_title


@pytest.mark.parametrize("title,drug,expected", [
    # Brand-led titles: the parenthesised active is the generic, not the name.
    ("RUXIENCE (RITUXIMAB-TVVZ) INJECTION", "RITUXIMAB", "RUXIENCE"),
    ("LIPITOR (ATORVASTATIN CALCIUM) TABLET", "ATORVASTATIN", "LIPITOR"),
    # A form word never becomes part of the name.
    ("AMBIEN CR TABLETS", "ZOLPIDEM", "AMBIEN CR"),
    ("ADVIL LIQUI-GELS [HALEON US HOLDINGS LLC]", "IBUPROFEN", "ADVIL LIQUI-GELS"),
])
def test_the_leading_title_segment_is_the_product_name(title, drug, expected):
    assert product_name_from_title(title, drug) == expected


@pytest.mark.parametrize("title,drug", [
    # The generic already counts in the gate; its salt form would only add
    # words like "sodium" that appear in unrelated warnings.
    ("LEVOTHYROXINE SODIUM TABLET [BRYANT RANCH PREPACK]", "LEVOTHYROXINE"),
    ("PANTOPRAZOLE SODIUM DELAYED-RELEASE TABLET", "PANTOPRAZOLE"),
    ("LEVOTHYROXINE", "LEVOTHYROXINE"),
])
def test_a_generic_led_title_adds_no_alias(title, drug):
    assert product_name_from_title(title, drug) == ""


def test_a_title_that_is_only_a_dosage_form_yields_nothing():
    assert product_name_from_title("TABLETS", "RITUXIMAB") == ""
    assert product_name_from_title("", "RITUXIMAB") == ""
    assert product_name_from_title(None, "RITUXIMAB") == ""


def test_the_title_alone_is_enough_without_a_drug():
    assert product_name_from_title("RUXIENCE (RITUXIMAB-TVVZ) INJECTION") == "RUXIENCE"


def test_the_curated_mapping_still_answers_without_a_connection():
    # Unit callers (and the evaluation harness before this change) have no
    # connection: the curated names must keep working on their own.
    assert brand_names_for("ATORVASTATIN") == ["LIPITOR"]
    assert brand_names_for("  atorvastatin ") == ["LIPITOR"]
    assert brand_names_for("NOT A DRUG") == []
    assert brand_names_for("") == []
