#!/usr/bin/env python3
"""Phase 1 ingestion orchestrator (spec §7):

    download (optional) -> parse -> validate -> dedupe decisions -> normalize
    -> load PostgreSQL -> dedup flagging -> data quality report

Usage:
    python scripts/run_ingestion.py --fixtures            # sample data (tests/dev)
    python scripts/run_ingestion.py --quarters 2024q1,2024q2
    python scripts/run_ingestion.py --quarter-dirs 2024q1=/path/to/dir
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings                      # noqa: E402
from app.faers.dedupe import VersionRecord           # noqa: E402
from app.faers.parse import (discover_quarter_files, normalize_quarter,  # noqa: E402
                             parse_quarter)
from app.faers.provenance import archive_hashes, code_revision  # noqa: E402
from app.faers.quality import QualityReport          # noqa: E402
from app.faers.transform import transform_quarter    # noqa: E402
from app.repositories import loader, signal_repository  # noqa: E402
from psycopg2.extras import Json                      # noqa: E402

# Required per quarter. OUTC is optional: old archives and the fixture set
# may not ship it, and a quarter without it simply has no outcome rows.
DATASETS = ("demo", "drug", "reac")
OPTIONAL_DATASETS = ("outc",)

# Advisory-lock id for the single-writer ingestion pipeline (spec §7).
INGEST_LOCK_ID = 8115201


def _version_records_from_demo(parsed_demo) -> list[VersionRecord]:
    fm = parsed_demo.field_map
    df = parsed_demo.frame
    pid = df[fm["primaryid"]].tolist()
    cid = df[fm["caseid"]].tolist() if fm.get("caseid") else pid
    fda = df[fm["fda_dt"]].tolist() if fm.get("fda_dt") else [None] * len(df)
    ver = df[fm["fda_version"]].tolist() if fm.get("fda_version") else [None] * len(df)
    records = []
    for i in range(len(df)):
        records.append(VersionRecord(
            case_id=str(cid[i]).strip(),
            primaryid=str(pid[i]).strip(),
            fda_dt=str(fda[i]).strip() if fda[i] else None,
            fda_version=str(ver[i]).strip() if ver[i] else None,
        ))
    return records


def resolve_quarter_dirs(args) -> list[tuple[str, Path]]:
    """Return [(quarter, dir)] from --fixtures, --quarter-dirs, or --quarters."""
    pairs: list[tuple[str, Path]] = []
    if args.fixtures:
        root = Path(args.samples_root)
        for d in sorted(root.glob("fixture_*")):
            q = d.name.replace("fixture_", "")
            pairs.append((normalize_quarter(q), d))
        if not pairs:
            raise SystemExit(f"No fixture_* directories found under {root}")
        return pairs
    if args.quarter_dirs:
        for spec in args.quarter_dirs.split(","):
            q, _, path = spec.partition("=")
            pairs.append((normalize_quarter(q), Path(path)))
        return pairs
    root = Path(args.raw_root)
    for q in [x.strip() for x in args.quarters.split(",") if x.strip()]:
        q = normalize_quarter(q)
        pairs.append((q, root / q))
    return pairs


def _loaded_quarter_dirs(conn, pairs, raw_root, *,
                         allow_loaded_rows: bool = False
                         ) -> tuple[dict[str, Path], list[str]]:
    """(quarter -> DEMO directory, quarters to decide from their loaded rows).

    Deduplication must see all versions of all cases (spec §7); a partial
    run must never demote cases from quarters outside its own scope, so every
    quarter present in `cases` needs a DEMO file.

    `allow_loaded_rows` exists for `--fixtures` only. The sample set ships DEMO
    files for 2024q1/q2, and a dev database that already holds other quarters
    must still reproduce the CI step; those quarters come back in the second
    element (their records are rebuilt from the rows they already loaded)
    instead of failing the run. Real loads keep the strict behaviour: a
    missing archive is an error naming the quarter and its expected path.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT source_quarter FROM cases ORDER BY 1")
        loaded = [r[0] for r in cur.fetchall()]
    known = {q: d for q, d in pairs if Path(d).exists()}
    out: dict[str, Path] = {}
    from_rows: list[str] = []
    missing: list[str] = []
    for q in loaded:
        d = known.get(q) or Path(raw_root) / q
        if d.exists():
            out[q] = d
        elif allow_loaded_rows:
            from_rows.append(q)
        else:
            missing.append(f"{q} (expected {d})")
    if missing:
        raise RuntimeError(
            "Deduplication needs DEMO files for every loaded quarter; missing: "
            + ", ".join(missing)
            + ". Download them first, or run with --skip-dedup to leave "
              "is_current flags unchanged."
        )
    return out, from_rows


def _version_records_from_loaded_rows(conn, quarter: str) -> list[VersionRecord]:
    """Rebuild a quarter's version records from the rows it already loaded.

    Only used under `--fixtures` for a quarter with no DEMO file. The rows in
    `cases` carry the same FDA_DT (`report_date`) and FDA_VERSION (`version`,
    stored as COALESCE(version, FDA_DT) by the loader) the archive had, so the
    rule reaches the same decision the original load did. Rows rejected at
    validation were never loaded, so they cannot be a case's winner; that is
    the one way this can differ from a full-DEMO pass, and it never leaves a
    case_id without exactly one current version.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT case_id, primaryid, report_date, version FROM cases "
            "WHERE source_quarter = %s", (quarter,))
        rows = cur.fetchall()
    records: list[VersionRecord] = []
    for case_id, primaryid, report_date, version in rows:
        # The loader stores COALESCE(fda_version, FDA_DT); a value equal to the
        # report date is that marker, not an explicit version number.
        fda_version = version if version and version != report_date else None
        records.append(VersionRecord(
            case_id=str(case_id).strip(),
            primaryid=str(primaryid).strip(),
            fda_dt=str(report_date).strip() if report_date else None,
            fda_version=str(fda_version).strip() if fda_version else None,
        ))
    return records


def _acquire_ingest_lock(conn) -> bool:
    """Take the single-writer pipeline lock; False if another run is active."""
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s)", (INGEST_LOCK_ID,))
        got = cur.fetchone()[0]
    conn.commit()
    return got


def _recover_orphaned_runs(conn) -> int:
    """Mark runs left 'running' by a killed client as failed (spec §39).

    Only called while holding INGEST_LOCK_ID, so any 'running' row is
    provably orphaned — a live concurrent run cannot exist.
    """
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE ingest_runs SET status = 'failed', finished_at = now(), "
            "error = %s WHERE status = 'running'",
            ("orphaned: client process died before completion "
             "(recovered on next start)",),
        )
        recovered = cur.rowcount
    conn.commit()
    return recovered


def _persist_run_report(conn, run_id, report) -> None:
    """(Re)write this run's quality-report row; exactly one row per run_id.

    Called after EVERY quarter so a client killed mid-run can never lose
    the stats of quarters that already loaded (regression: 2024q3's report
    was lost to a client disconnect even though its data loaded fine).
    """
    with conn.cursor() as cur:
        cur.execute("DELETE FROM data_quality_reports WHERE run_id = %s",
                    (run_id,))
        cur.execute(
            "INSERT INTO data_quality_reports (run_id, quarters, report) "
            "VALUES (%s, %s, %s)",
            (run_id, list(report.quarters), json.dumps(report.as_dict())),
        )
    conn.commit()


def _dedup_pass(conn, pairs, raw_root, *,
                allow_loaded_rows: bool = False) -> loader.LoadStats:
    dirs, from_rows = _loaded_quarter_dirs(
        conn, pairs, raw_root, allow_loaded_rows=allow_loaded_rows)
    all_records: list[VersionRecord] = []
    for q in sorted(dirs):
        parsed = parse_quarter(dirs[q], q, datasets=("demo",))
        all_records.extend(_version_records_from_demo(parsed["demo"]))
    for q in sorted(from_rows):
        records = _version_records_from_loaded_rows(conn, q)
        print(f"[ingest] dedup: no DEMO file for {q}; deciding its versions "
              f"from {len(records)} loaded row(s)")
        all_records.extend(records)
    return loader.apply_dedup(conn, all_records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run FAERS ingestion pipeline")
    parser.add_argument("--quarters", default=",".join(settings.faers_quarters()))
    parser.add_argument("--quarter-dirs", default=None,
                        help="Explicit QUARTER=DIR pairs, comma separated")
    parser.add_argument("--fixtures", action="store_true",
                        help="Ingest data/samples/fixture_* directories")
    parser.add_argument("--samples-root", default=str(Path(__file__).resolve().parents[1] / "data" / "samples"))
    parser.add_argument("--raw-root", default=str(settings.faers_data_path()))
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--skip-dedup", action="store_true")
    parser.add_argument("--dedup-only", action="store_true",
                        help="Skip parsing/loading; recompute is_current flags "
                             "from DEMO files of all loaded quarters")
    args = parser.parse_args(argv)

    database_url = args.database_url or settings.database_url()
    pairs = resolve_quarter_dirs(args)

    conn = loader.connect(database_url)
    if args.dedup_only:
        try:
            if not _acquire_ingest_lock(conn):
                raise SystemExit("Another ingestion run is active (advisory "
                                 "lock held); refusing to run dedup concurrently.")
            stats = _dedup_pass(conn, pairs, args.raw_root,
                                allow_loaded_rows=args.fixtures)
            print(f"[dedup] current={stats.marked_current} stale={stats.marked_stale}")
            return 0
        finally:
            conn.close()

    if not _acquire_ingest_lock(conn):
        conn.close()
        raise SystemExit("Another ingestion run is active (advisory lock "
                         "held); refusing to start.")
    recovered = _recover_orphaned_runs(conn)
    if recovered:
        print(f"[ingest] recovered {recovered} orphaned run(s) left by a "
              f"killed client")

    report = QualityReport()
    started = time.time()
    run_id = None
    try:
        # Provenance is captured here because it cannot be recovered later:
        # the archives this run parsed and the code that parsed them.
        archives = archive_hashes([q for q, _ in pairs], args.raw_root)
        revision = code_revision()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ingest_runs "
                "(quarters, status, archive_sha256s, code_revision) "
                "VALUES (%s, 'running', %s, %s) RETURNING run_id",
                ([q for q, _ in pairs], Json(archives), revision),
            )
            run_id = cur.fetchone()[0]
        conn.commit()
        print(f"[ingest] provenance: revision {revision or 'not recorded'}; "
              f"archive hashes {len(archives)}/{len(pairs)} quarter(s)")

        total_load = loader.LoadStats()
        for quarter, directory in pairs:
            print(f"[ingest] {quarter}: parsing {directory}")
            found = discover_quarter_files(directory, quarter)
            datasets = DATASETS + tuple(d for d in OPTIONAL_DATASETS
                                        if d in found)
            parsed = parse_quarter(directory, quarter, datasets=datasets)
            rows, stats = transform_quarter(parsed)
            ls = loader.load_quarter(conn, quarter, rows)
            for attr in ("cases_inserted", "cases_skipped", "drugs_inserted",
                         "drugs_skipped", "events_inserted", "events_skipped",
                         "outcomes_inserted", "outcomes_skipped"):
                setattr(total_load, attr, getattr(total_load, attr) + getattr(ls, attr))
            report.add_stats(stats)
            print(f"[ingest] {quarter}: cases={len(rows['cases'])} "
                  f"drugs={len(rows['case_drugs'])} events={len(rows['case_events'])} "
                  f"outcomes={len(rows['outcomes'])} "
                  f"(inserted cases {ls.cases_inserted}, skipped {ls.cases_skipped})")
            report.status = "partial"
            _persist_run_report(conn, run_id, report)
            print(f"[ingest] {quarter}: quality stats persisted (partial)")

        if not args.skip_dedup:
            print("[ingest] computing current versions (dedup) across all "
                  "loaded quarters")
            dedup_stats = _dedup_pass(conn, pairs, args.raw_root,
                                      allow_loaded_rows=args.fixtures)
            print(f"[ingest] current={dedup_stats.marked_current} "
                  f"stale={dedup_stats.marked_stale}")

        # The signal page reads per-quarter drug/event/population margins
        # instead of counting them per view (migration 004). They depend on
        # is_current, so they are rebuilt after the dedup pass, in this run's
        # transaction: a failure here rolls back with the run.
        print("[ingest] rebuilding per-quarter margins (population, drug, event)")
        margins = signal_repository.refresh_quarter_margins(conn)
        conn.commit()
        print(f"[ingest] margins: {margins}")

        counts = loader.database_counts(conn)
        report.set_database_counts(counts)
        report.notes.append(
            "Dedup flags is_current per case_id; all versions retained (never deleted)."
        )
        report.status = "complete"
        out_path = report.write(Path(settings.processed_data_path()))
        _persist_run_report(conn, run_id, report)
        with conn.cursor() as cur:
            duration = time.time() - started
            cur.execute(
                "UPDATE ingest_runs SET finished_at = now(), status = 'succeeded', "
                "duration_seconds = %s WHERE run_id = %s",
                (duration, run_id),
            )
        conn.commit()
        print(f"[ingest] quality report: {out_path}")
        print(f"[ingest] done in {duration:.1f}s; db counts: {counts}")
        return 0
    except BaseException as exc:
        # BaseException: KeyboardInterrupt must also mark the run failed;
        # SIGKILL leaves 'running' rows that the next start recovers.
        conn.rollback()
        if run_id is not None:
            try:
                if report.quarters:
                    _persist_run_report(conn, run_id, report)
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE ingest_runs SET finished_at = now(), status = 'failed', "
                        "error = %s WHERE run_id = %s",
                        (str(exc)[:2000], run_id),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
        print(f"[ingest] FAILED: {exc}", file=sys.stderr)
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
