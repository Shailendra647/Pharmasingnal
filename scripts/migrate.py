#!/usr/bin/env python3
"""Apply SQL migrations in lexical order (see docs/plans/04).

Idempotent: applied files are recorded in schema_migrations and skipped.
Each file is applied in its own transaction.

A database built by an earlier release can carry ledger rows for files that no
longer exist. Those are reconciled against HISTORICAL_ALIASES below, so the
ledger ends up describing the migrations that are actually on disk — the same
rows a fresh deploy gets — and any row nothing on disk can explain stops the
run instead of being ignored.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# app before psycopg2: importing app runs the venv bootstrap (app/bootstrap.py),
# so a system interpreter missing psycopg2 re-runs this script under .venv/
# instead of dying on the import below.
from app.config import settings  # noqa: E402
import psycopg2  # noqa: E402

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"

# Ledger rows left by releases that shipped these files under other names. The
# schema they created is what the replacement creates today, so once the
# replacement is recorded the old row is history nothing can be applied from.
HISTORICAL_ALIASES = {
    "006_investigation_dossiers.sql": "006_dossier_copies.sql",
    "007_dossier_permalinks.sql": "006_dossier_copies.sql",
}


class MigrationLedgerError(RuntimeError):
    """schema_migrations names a migration that is neither on disk nor known."""


def _check_ledger(applied: set[str], names: set[str]) -> None:
    """Refuse to run against a ledger that nothing on disk accounts for."""
    unknown = sorted(name for name in applied
                     if name not in names and name not in HISTORICAL_ALIASES)
    if unknown:
        raise MigrationLedgerError(
            "schema_migrations records migrations that no longer exist: "
            + ", ".join(unknown)
            + ". Restore the file, or name its replacement in "
              "HISTORICAL_ALIASES (scripts/migrate.py).")
    gone_targets = sorted({new for new in HISTORICAL_ALIASES.values()
                           if new not in names})
    if gone_targets:
        raise MigrationLedgerError(
            "HISTORICAL_ALIASES points at files that are no longer on disk: "
            + ", ".join(gone_targets))


def _reconcile_ledger(conn, applied: set[str], names: set[str]) -> list[str]:
    """Delete legacy rows whose replacement is recorded; return what went.

    A row is only removed once its replacement is applied, so a database that
    somehow recorded an alias without the schema it describes keeps the row as
    the warning sign it is.
    """
    superseded = sorted((old, new) for old, new in HISTORICAL_ALIASES.items()
                        if old in applied and new in names and new in applied)
    if not superseded:
        return []
    with conn.cursor() as cur:
        cur.execute("DELETE FROM schema_migrations WHERE filename = ANY(%s)",
                    ([old for old, _ in superseded],))
    conn.commit()
    return [f"{old} -> {new}" for old, new in superseded]


def apply_migrations(database_url: str | None = None, migrations_dir: Path | None = None) -> list[str]:
    url = database_url or settings.database_url()
    mdir = migrations_dir or MIGRATIONS_DIR
    files = sorted(p for p in mdir.glob("*.sql") if not p.name.endswith("_down.sql"))
    applied_now: list[str] = []

    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
            """)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT filename FROM schema_migrations")
            done = {row[0] for row in cur.fetchall()}

        names = {path.name for path in files}
        _check_ledger(done, names)

        for path in files:
            if path.name in done:
                continue
            print(f"[migrate] applying {path.name}")
            try:
                with conn.cursor() as cur:
                    cur.execute(path.read_text(encoding="utf-8"))
                    cur.execute(
                        "INSERT INTO schema_migrations (filename) VALUES (%s)",
                        (path.name,),
                    )
                conn.commit()
                applied_now.append(path.name)
            except Exception as exc:
                conn.rollback()
                print(f"[migrate] FAILED {path.name}: {exc}", file=sys.stderr)
                raise

        for row in _reconcile_ledger(conn, done | set(applied_now), names):
            print(f"[migrate] reconciled legacy ledger row {row}")
    finally:
        conn.close()
    return applied_now


def main(argv: list[str] | None = None) -> int:
    url = None
    if argv and "--test" in argv:
        url = settings.test_database_url()
    try:
        applied = apply_migrations(url)
    except MigrationLedgerError as exc:
        print(f"[migrate] {exc}", file=sys.stderr)
        return 1
    if applied:
        print(f"[migrate] applied {len(applied)} migration(s): {applied}")
    else:
        print("[migrate] nothing to apply (up to date)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
