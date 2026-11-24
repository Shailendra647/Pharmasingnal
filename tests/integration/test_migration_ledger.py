"""The migration ledger: a database with history and a fresh one must agree.

The dev database carried two ledger rows for migration files that no longer
exist (006_investigation_dossiers.sql, 007_dossier_permalinks.sql) and a
label_products.labeler column no migration created. Reconciling those is only
worth doing if a database that lived through that history ends up identical to
one built today — same schema, same ledger — which is what these pin.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import psycopg2
from psycopg2.extensions import quote_ident
import pytest

from scripts.create_databases import ensure_database
from scripts.migrate import (HISTORICAL_ALIASES, MigrationLedgerError,
                             apply_migrations)
from tests.conftest import admin_database_url, require_database, scratch_database_url

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
DROP_LABELER = "009_label_products_drop_labeler.sql"
LEGACY_ROWS = ("006_investigation_dossiers.sql", "007_dossier_permalinks.sql")


def _disk() -> set[str]:
    return {p.name for p in MIGRATIONS.glob("*.sql")
            if not p.name.endswith("_down.sql")}


def _ledger(url: str) -> set[str]:
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT filename FROM schema_migrations")
            return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def _schema(url: str) -> list[tuple]:
    """Every column of every table, in a stable order."""
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' ORDER BY 1, 2"
            )
            return cur.fetchall()
    finally:
        conn.close()


def _label_products(url: str) -> list[tuple]:
    """Every recorded label product, in a stable order."""
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT drug, set_id, product_name, spl_title "
                "FROM label_products ORDER BY drug"
            )
            return cur.fetchall()
    finally:
        conn.close()


def _scratch(name: str):
    url = scratch_database_url(name)
    try:
        ensure_database(url)
    except psycopg2.OperationalError as exc:
        require_database(f"PostgreSQL not available for the ledger tests: {exc}")
    return url


def _drop(url: str) -> None:
    conn = psycopg2.connect(admin_database_url(url))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            name = urlparse(url).path.lstrip("/")
            cur.execute(f"DROP DATABASE IF EXISTS {quote_ident(name, cur)}")
    finally:
        conn.close()


def _execute(url: str, statements: list[tuple[str, tuple]]) -> None:
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            for sql, params in statements:
                cur.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# the alias table
# ---------------------------------------------------------------------------
def test_every_alias_names_a_gone_file_and_a_live_replacement():
    names = _disk()
    for old, new in HISTORICAL_ALIASES.items():
        assert old not in names, f"{old} is on disk again; the alias is stale"
        assert new in names, f"{old} points at {new}, which does not exist"


# ---------------------------------------------------------------------------
# convergence
# ---------------------------------------------------------------------------
def test_a_legacy_database_converges_on_the_fresh_schema():
    legacy = _scratch("pharmasignal_ledger_legacy")
    fresh = _scratch("pharmasignal_ledger_fresh")
    try:
        apply_migrations(legacy)
        # Rebuild the state an earlier release left: the column its own 008
        # created (holding the value that revision wrote), the two ledger rows
        # for files that no longer exist, and no record of the migration that
        # resolves both.
        _execute(legacy, [
            ("ALTER TABLE label_products ADD COLUMN labeler TEXT", ()),
            ("INSERT INTO label_products "
             "(drug, set_id, product_name, spl_title, labeler) "
             "VALUES ('ATORVASTATIN', 'set-a', 'LIPITOR', 'LIPITOR tablet', "
             "'VIATRIS SPECIALTY LLC')", ()),
            ("DELETE FROM schema_migrations WHERE filename = %s", (DROP_LABELER,)),
        ] + [("INSERT INTO schema_migrations (filename) VALUES (%s)", (name,))
             for name in LEGACY_ROWS])

        assert apply_migrations(legacy) == [DROP_LABELER]

        apply_migrations(fresh)

        assert _ledger(legacy) == _ledger(fresh) == _disk()
        assert _schema(legacy) == _schema(fresh)
        # The row outlives the column: only the stray one went.
        assert _label_products(legacy) == [
            ("ATORVASTATIN", "set-a", "LIPITOR", "LIPITOR tablet")]
    finally:
        for url in (legacy, fresh):
            _drop(url)


def test_a_ledger_row_nothing_explains_stops_the_run():
    url = _scratch("pharmasignal_ledger_unknown")
    try:
        apply_migrations(url)
        _execute(url, [
            ("INSERT INTO schema_migrations (filename) VALUES (%s)",
             ("999_never_existed.sql",)),
        ])

        with pytest.raises(MigrationLedgerError, match="999_never_existed.sql"):
            apply_migrations(url)
    finally:
        _drop(url)
