"""OUTC (outcomes) rows: parsed, normalized, deduplicated, and counted.

The outcomes file is optional, so these tests pin both halves: a quarter that
ships OUTC produces one row per (report, code), and a quarter without it simply
has no outcome rows instead of an error. Codes outside the published
vocabulary are counted, never stored.
"""
from __future__ import annotations

from pathlib import Path

from app.faers.parse import parse_quarter
from app.faers.transform import transform_quarter

DEMO = (
    "PRIMARYID\tCASEID\tAGE\tAGE_COD\tSEX\n"
    "1\tC1\t45\tYR\tF\n"
    "2\tC2\t60\tYR\tM\n"
)
DRUG = (
    "PRIMARYID\tDRUG_SEQ\tDRUGNAME\tROLE_COD\n"
    "1\t1\tMETFORMIN\tPS\n"
    "2\t1\tASPIRIN\tPS\n"
)
REAC = "PRIMARYID\tPT\n1\tNAUSEA\n2\tRASH\n"
# de (lower case) and DE are one report/code pair; XX is unknown; 9 is orphaned.
OUTC = (
    "PRIMARYID\tOUTC_COD\n"
    "1\tde\n"
    "1\tDE\n"
    "1\tXX\n"
    "2\tHO\n"
    "9\tDE\n"
)


def _quarter(tmp_path: Path, outc: str | None) -> Path:
    q = tmp_path / "2024q1"
    q.mkdir()
    (q / "DEMO24q1.txt").write_text(DEMO, encoding="utf-8")
    (q / "DRUG24q1.txt").write_text(DRUG, encoding="utf-8")
    (q / "REAC24q1.txt").write_text(REAC, encoding="utf-8")
    if outc is not None:
        (q / "OUTC24q1.txt").write_text(outc, encoding="utf-8")
    return q


def test_outcomes_rows_are_kept_once_per_report_and_code(tmp_path):
    parsed = parse_quarter(_quarter(tmp_path, OUTC), "2024q1",
                           datasets=("demo", "drug", "reac", "outc"))
    rows, stats = transform_quarter(parsed)

    assert rows["outcomes"] == [("1", "C1", "DE"), ("2", "C2", "HO")]
    assert stats.outcomes_normalized == 2
    assert stats.outcome_rows_orphan == 1
    assert stats.outcome_rows_unknown_code == 1


def test_quarter_without_outcomes_file_has_no_outcome_rows(tmp_path):
    parsed = parse_quarter(_quarter(tmp_path, None), "2024q1")
    rows, stats = transform_quarter(parsed)

    assert rows["outcomes"] == []
    assert stats.outcomes_normalized == 0
    assert stats.outcome_rows_orphan == 0
    assert stats.outcome_rows_unknown_code == 0


def test_outcomes_stats_are_reported(tmp_path):
    parsed = parse_quarter(_quarter(tmp_path, OUTC), "2024q1",
                           datasets=("demo", "drug", "reac", "outc"))
    _, stats = transform_quarter(parsed)

    report = stats.as_dict()
    assert report["outcomes_normalized"] == 2
    assert report["outcome_rows_orphan"] == 1
    assert report["outcome_rows_unknown_code"] == 1
