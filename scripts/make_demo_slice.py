#!/usr/bin/env python3
"""Build a smaller real FAERS quarter directory that fits a 1 GB database.

The full 2024Q1-2025Q4 corpus needs about 15 GB and one full quarter (2025Q4,
385,288 cases) needs about 2.15 GB with indexes. Render's Free Postgres holds
1 GB, so this script filters one quarter down to the cases whose PRIMARY
SUSPECT drug is one of the top-N drugs. The output is a normal quarter
directory (DEMO/DRUG/REAC/OUTC files, same delimiter and header) that
`scripts/run_ingestion.py --quarter-dirs QUARTER=DIR` ingests unchanged.

The data stays real FAERS data. Only the scope changes: statistics computed
on the slice use the slice as their background, so they are not the
full-corpus numbers shown in the README.

Usage:
    python scripts/make_demo_slice.py --quarter 2025q4 --top 20 \
        --raw-root data/raw/FAERS --output /tmp/slice_2025q4
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.faers.normalize import load_aliases, normalize_drug_name  # noqa: E402
from app.faers.parse import normalize_quarter, sniff_delimiter  # noqa: E402

DATASETS = ("demo", "drug", "reac", "outc")


def _find_files(quarter_dir: Path, quarter: str) -> dict[str, Path]:
    tags = {quarter.upper(), quarter[2:].upper()}
    found: dict[str, Path] = {}
    for path in sorted(quarter_dir.glob("*.txt")):
        name = path.name.upper()
        for ds in DATASETS:
            prefix = ds.upper()
            if name.startswith(prefix) and any(t in name for t in tags):
                found.setdefault(ds, path)
    return found


def _header_index(header: str, sep: str, *names: str) -> list[int]:
    cols = [c.strip().strip('"').lower() for c in header.rstrip("\r\n").split(sep)]
    out = []
    for n in names:
        if n not in cols:
            raise SystemExit(f"Column {n!r} not found in header: {cols[:12]}")
        out.append(cols.index(n))
    return out


def _rank_drugs(drug_path: Path, sep: str, aliases: dict[str, str]) -> Counter:
    counts: Counter = Counter()
    with drug_path.open("r", encoding="latin-1", newline="") as fh:
        header = fh.readline()
        i_pid, i_role, i_name = _header_index(header, sep, "primaryid", "role_cod", "drugname")
        for line in fh:
            parts = line.rstrip("\r\n").split(sep)
            if len(parts) <= max(i_pid, i_role, i_name):
                continue
            if parts[i_role].strip().upper() != "PS":
                continue
            name = normalize_drug_name(parts[i_name], aliases)
            if name:
                counts[name] += 1
    return counts


def _target_ids(drug_path: Path, sep: str, aliases: dict[str, str],
                wanted: set[str]) -> set[str]:
    ids: set[str] = set()
    with drug_path.open("r", encoding="latin-1", newline="") as fh:
        header = fh.readline()
        i_pid, i_role, i_name = _header_index(header, sep, "primaryid", "role_cod", "drugname")
        for line in fh:
            parts = line.rstrip("\r\n").split(sep)
            if len(parts) <= max(i_pid, i_role, i_name):
                continue
            if parts[i_role].strip().upper() != "PS":
                continue
            name = normalize_drug_name(parts[i_name], aliases)
            if name in wanted:
                ids.add(parts[i_pid].strip())
    return ids


def _filter_file(src: Path, dst: Path, sep: str, ids: set[str]) -> tuple[int, int]:
    kept = total = 0
    with src.open("r", encoding="latin-1", newline="") as fin, \
            dst.open("w", encoding="latin-1", newline="") as fout:
        header = fin.readline()
        fout.write(header)
        i_pid, = _header_index(header, sep, "primaryid")
        for line in fin:
            total += 1
            parts = line.rstrip("\r\n").split(sep)
            if len(parts) > i_pid and parts[i_pid].strip() in ids:
                fout.write(line)
                kept += 1
    return kept, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quarter", default="2025q4")
    parser.add_argument("--raw-root", default="data/raw/FAERS")
    parser.add_argument("--output", required=True, help="Directory for the filtered quarter")
    parser.add_argument("--top", type=int, default=20,
                        help="Keep cases whose PRIMARY SUSPECT drug is in the top-N drugs")
    parser.add_argument("--drugs", default=None,
                        help="Comma-separated normalized drug names instead of --top")
    args = parser.parse_args(argv)

    q = normalize_quarter(args.quarter)
    src_dir = Path(args.raw_root) / q
    files = _find_files(src_dir, q)
    missing = [d for d in ("demo", "drug", "reac") if d not in files]
    if missing:
        raise SystemExit(f"Missing datasets in {src_dir}: {missing}")

    aliases = load_aliases()
    drug_path = files["drug"]
    sep = sniff_delimiter(drug_path)

    if args.drugs:
        wanted = {normalize_drug_name(x, aliases) for x in args.drugs.split(",") if x.strip()}
        wanted.discard(None)
    else:
        counts = _rank_drugs(drug_path, sep, aliases)
        wanted = {name for name, _ in counts.most_common(args.top)}
    if not wanted:
        raise SystemExit("No drugs selected")

    ids = _target_ids(drug_path, sep, aliases, wanted)
    if not ids:
        raise SystemExit("No PRIMARY SUSPECT cases match the selected drugs")

    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[slice] quarter {q}: top {len(wanted)} drug(s), {len(ids)} case(s)")
    print("[slice] drugs: " + ", ".join(sorted(wanted)))
    for ds in DATASETS:
        if ds not in files:
            continue
        kept, total = _filter_file(files[ds], out_dir / files[ds].name, sep, ids)
        print(f"[slice] {ds}: kept {kept} of {total} row(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
