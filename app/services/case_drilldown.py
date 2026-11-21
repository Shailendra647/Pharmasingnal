"""Masked, paginated report lists behind the signal page's 2x2 cells.

A cell in the contingency table is a set of FAERS report versions: (a) drug and
reaction, (b) drug without the reaction, (c) reaction without the drug, (d)
neither. This module turns one page of those rows into what the page prints.

Masking is deliberate and fixed here, not in the template:

  * the case identifier keeps only a short head and tail plus a stable digest,
    so rows stay distinguishable and a reader can audit the count without the
    page republishing an identifier;
  * exact ages become the same bands the drug page uses;
  * the receipt date is not shown at all — the quarter the report was loaded in
    is the date granularity the corpus promises;
  * sex, country and reporter type are reported exactly as recorded, and a
    missing value is "not recorded", never guessed.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

PAGE_SIZE = 25

# (a + b) is every report naming the drug, (a + c) every report naming the
# reaction, and d is the rest of the background.
CELLS: tuple[dict[str, str], ...] = (
    {"key": "a", "label": "Drug and reaction",
     "note": "reports that carry both terms"},
    {"key": "b", "label": "Drug only",
     "note": "reports that carry the drug without the reaction"},
    {"key": "c", "label": "Reaction only",
     "note": "reports that carry the reaction without the drug"},
    {"key": "d", "label": "Neither",
     "note": "reports that carry neither term"},
)
CELL_KEYS = tuple(cell["key"] for cell in CELLS)
_CELL_BY_KEY = {cell["key"]: cell for cell in CELLS}

SEX_LABELS = {"M": "Male", "F": "Female"}


def mask_reference(case_id: Any) -> str:
    """A short, stable stand-in for a report identifier.

    Head and tail keep the shape of the id, the digest keeps two reports that
    share both from looking identical. Short identifiers are masked whole.
    """
    raw = "" if case_id is None else str(case_id).strip()
    if not raw:
        return "—"
    if len(raw) <= 4:
        return "•" * len(raw)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4]
    return f"{raw[:2]}•••{raw[-2:]}·{digest}"


def age_band(years: Any) -> str:
    """The age band a report falls in; the exact value never leaves the server."""
    if years is None:
        return "not recorded"
    try:
        age = float(years)
    except (TypeError, ValueError):
        return "not recorded"
    if age < 18:
        return "<18"
    if age <= 44:
        return "18–44"
    if age <= 64:
        return "45–64"
    return "65+"


def present(row: dict[str, Any]) -> dict[str, Any]:
    """One stored case row as the masked fields the table prints."""
    return {
        "reference": mask_reference(row.get("case_id")),
        "quarter": row.get("source_quarter") or "—",
        "age_band": age_band(row.get("age_years")),
        "sex": SEX_LABELS.get(row.get("sex"), "not recorded"),
        "country": row.get("country") or "—",
        "reporter": row.get("reporter_type") or "—",
        "roles": row.get("roles") or None,
    }


def page_count(total: int, page_size: int = PAGE_SIZE) -> int:
    return max(1, math.ceil(total / page_size)) if total else 1


def build_page(cell: str, *, counts: dict[str, Any], total: int,
               page: int, page_size: int, rows: list[dict[str, Any]]
               ) -> dict[str, Any]:
    """The drilldown payload: selected cell, cell counts and one page of rows."""
    selected = _CELL_BY_KEY[cell]
    pages = page_count(total, page_size)
    return {
        "cell": cell,
        "label": selected["label"],
        "note": selected["note"],
        "cells": [
            {
                "key": item["key"],
                "label": item["label"],
                "note": item["note"],
                "count": int(counts.get(item["key"]) or 0),
                "selected": item["key"] == cell,
            }
            for item in CELLS
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "has_prev": page > 1,
        "has_next": page < pages,
        "rows": rows,
    }
