#!/usr/bin/env python3
"""Precompute the investigation dossiers the signal pages serve.

The panel on a signal page runs as soon as it is on screen, and the answer it
shows is a deterministic function of the pair's stored score row and the
drug's stored label chunks. Computing it once here means a reader gets an
answer from storage instead of spending a rate-limit token and one of the
global in-flight slots on a workflow run.

This is the ingest-time hook: scripts/refresh_quarter.py calls the same
service at the end of a refresh, and this CLI exists for backfills and for
running the step on its own.

Usage:
    python scripts/precompute_dossiers.py                    # screened pairs, both modes
    python scripts/precompute_dossiers.py --limit 1000
    python scripts/precompute_dossiers.py --drug ATORVASTATIN
    python scripts/precompute_dossiers.py --mode all --investigation-type numeric_only
    python scripts/precompute_dossiers.py --force            # ignore current dossiers

Exit code is 0 unless a pair failed, in which case it is 1 and the failures are
printed with their cause. Raising `--limit` is the backfill knob: a pair the
sweep skips is still served, because the first request for it computes and
stores the answer.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings                                   # noqa: E402
from app.services.investigation_service import InvestigationService  # noqa: E402

MODE_CHOICES = {
    "all": ("all",),
    "primary-suspect": ("primary_suspect",),
    "both": ("all", "primary_suspect"),
}

DEFAULT_LIMIT = 200


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Precompute investigation dossiers for screened pair/mode/type keys")
    parser.add_argument("--mode", choices=sorted(MODE_CHOICES), default="both")
    parser.add_argument("--investigation-type",
                        choices=["comprehensive", "numeric_only"],
                        default="comprehensive")
    parser.add_argument("--drug", default=None,
                        help="Restrict the sweep to one canonical drug")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help=f"Pairs per sweep, deepest evidence first; with "
                             f"both modes the limit is shared "
                             f"(default: {DEFAULT_LIMIT})")
    parser.add_argument("--force", action="store_true",
                        help="Recompute dossiers that are already current")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    limit = args.limit
    if limit <= 0:
        print("[dossiers] --limit must be positive", file=sys.stderr)
        return 2

    service = InvestigationService(args.database_url or settings.database_url())
    print(f"[dossiers] mode={args.mode}, type={args.investigation_type}, "
          f"limit={limit}"
          f"{', drug=' + args.drug.upper() if args.drug else ''}")
    stats = service.precompute(
        modes=MODE_CHOICES[args.mode],
        investigation_type=args.investigation_type,
        limit=limit,
        drug=args.drug,
        force=args.force,
    )
    print(f"[dossiers] candidates={stats['candidates']}, "
          f"computed={stats['computed']}, fresh={stats['fresh']}, "
          f"failed={stats['failed']}")
    for failure in stats["failures"][:20]:
        print(f"[dossiers]   FAILED {failure['drug']} / {failure['event']} "
              f"({failure['mode']}): {failure['error']}", file=sys.stderr)
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
