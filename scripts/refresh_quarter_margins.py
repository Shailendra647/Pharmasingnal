#!/usr/bin/env python3
"""Rebuild the per-quarter corpus margins (migration 004).

`run_ingestion.py` calls this after every load/dedup pass, so a normal pipeline
run needs nothing here. Use this script for a corpus that was loaded before
migration 004 existed, or after inserting cases by hand:

    python scripts/refresh_quarter_margins.py
    python scripts/refresh_quarter_margins.py --database-url postgresql://...

Writes quarter_population, drug_quarter_counts and event_quarter_counts in one
transaction: the signal page keeps serving the previous margins until commit.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings                              # noqa: E402
from app.repositories import loader, signal_repository       # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild per-quarter margins")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    conn = loader.connect(args.database_url or settings.database_url())
    started = time.time()
    try:
        stats = signal_repository.refresh_quarter_margins(conn)
        conn.commit()
    finally:
        conn.close()
    print(f"[margins] {stats} in {time.time() - started:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
