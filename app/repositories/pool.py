"""Database connection pool for PharmaSignal (spec §46, Phase 2).

Provides thread-safe connection pooling via psycopg2.pool.ThreadedConnectionPool
to eliminate TCP handshake and authentication overhead across web requests.
"""
from __future__ import annotations

import atexit
import logging
import os
import threading
from contextlib import contextmanager
from typing import Any, Generator
from urllib.parse import urlparse

import psycopg2
from psycopg2.pool import PoolError, ThreadedConnectionPool

logger = logging.getLogger(__name__)

_POOLS: dict[str, ThreadedConnectionPool] = {}
_LOCK = threading.Lock()

# Pool sizing defaults (configurable via environment)
DEFAULT_MIN_CONN = int(os.environ.get("DB_POOL_MIN", "1"))
DEFAULT_MAX_CONN = int(os.environ.get("DB_POOL_MAX", "10"))


def _env_int(name: str, default: int) -> int:
    """A positive integer from the environment, or the default."""
    try:
        return max(1, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


# --- statement timeouts ----------------------------------------------------
# Two budgets, both in milliseconds, because the corpus grows but the worker
# does not:
#
# * DEFAULT_STATEMENT_TIMEOUT_MS bounds every statement on a web connection, so
#   no read can outlive the worker that is waiting for it. It is kept below
#   gunicorn's WEB_TIMEOUT (90 s), so PostgreSQL cancels the statement first and
#   the request answers 503 — instead of gunicorn killing the worker mid-response
#   and the reader seeing a 502 with a connection reset.
# * LIST_STATEMENT_TIMEOUT_MS is tighter and scoped to one transaction. /signals
#   and /signals.csv are the reads whose cost grows with the corpus (a deep
#   OFFSET, an ILIKE across a million pairs), so they fail fast and ask for a
#   narrower filter rather than holding a pool connection for a minute.
DEFAULT_STATEMENT_TIMEOUT_MS = _env_int("DB_STATEMENT_TIMEOUT_MS", 60_000)
LIST_STATEMENT_TIMEOUT_MS = _env_int("DB_LIST_STATEMENT_TIMEOUT_MS", 5_000)
# Autocomplete fires on every keystroke and matches '%term%' across a corpus of
# millions of drug and reaction rows. A trigram index (migration 013) serves it
# when pg_trgm is installed; this budget is the backstop for the corpus it is
# not, and answers a 503 instead of holding a worker for the whole scan.
SEARCH_STATEMENT_TIMEOUT_MS = _env_int("DB_SEARCH_STATEMENT_TIMEOUT_MS", 2_000)


def statement_timeout_option() -> str:
    """libpq `options` value applied to every web connection."""
    return f"-c statement_timeout={DEFAULT_STATEMENT_TIMEOUT_MS}"


def apply_statement_timeout(conn: Any, milliseconds: int) -> None:
    """Tighten the budget for the current transaction only.

    set_config(..., is_local => true) is the parameterizable form of
    `SET LOCAL statement_timeout`: the duration travels as a bind parameter and
    the value reverts when the transaction ends (the wrapper rolls back on
    close), so a tight budget on one read cannot leak into the next request
    that borrows the same pooled connection.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('statement_timeout', %s, true)",
                    (str(max(1, int(milliseconds))),))


class PooledConnectionWrapper:
    """Wraps a psycopg2 connection checked out from a ThreadedConnectionPool.

    When close() is called, rolls back any uncommitted transaction state and
    returns the connection to the pool rather than closing the physical socket.
    """

    def __init__(
        self,
        pool: ThreadedConnectionPool,
        conn: psycopg2.extensions.connection,
    ) -> None:
        self._pool = pool
        self._conn = conn
        self._returned = False

    def close(self) -> None:
        if not self._returned:
            self._returned = True
            try:
                if not self._conn.closed:
                    self._conn.rollback()
            except Exception:
                pass
            try:
                self._pool.putconn(self._conn)
            except Exception as exc:
                logger.warning("Failed to return connection to pool: %s", exc)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def get_pool(
    database_url: str,
    minconn: int = DEFAULT_MIN_CONN,
    maxconn: int = DEFAULT_MAX_CONN,
) -> ThreadedConnectionPool:
    """Get or lazily initialize a ThreadedConnectionPool for the given database URL."""
    with _LOCK:
        if database_url not in _POOLS:
            _POOLS[database_url] = ThreadedConnectionPool(
                minconn=minconn,
                maxconn=maxconn,
                dsn=database_url,
                options=statement_timeout_option(),
            )
        return _POOLS[database_url]


# Failures of acquisition: the pool could not be built, had no connection to
# lend, or could not open one. Those are the cases where a direct connection is
# a genuinely equivalent service. Anything else — a wrapper that fails to
# construct, a bug inside the pool after it handed a connection over — is a
# defect to surface, not an excuse to bypass pooling silently.
_ACQUISITION_FAILURES = (PoolError, psycopg2.OperationalError)


def _safe_target(database_url: str) -> str:
    """Host:port/dbname for a log line — never the DSN, which may carry a password."""
    try:
        if "://" in database_url:
            parsed = urlparse(database_url)
            return (f"{parsed.hostname or 'localhost'}:{parsed.port or 5432}"
                    f"/{parsed.path.lstrip('/') or '?'}")
        parts = psycopg2.extensions.parse_dsn(database_url)
        return f"{parts.get('host', 'localhost')}:{parts.get('port', 5432)}/{parts.get('dbname', '?')}"
    except Exception:
        return "database"


def get_pooled_connection(
    database_url: str,
    connect_timeout: int = 10,
) -> PooledConnectionWrapper | psycopg2.extensions.connection:
    """Acquire a connection from the pool, degrading to a direct one if it cannot.

    The fallback is limited to acquisition failures and is logged: a pool that
    cannot hand out a connection is a degraded state the operator should see,
    and a pool whose connection breaks after acquisition is a bug that the
    fallback would otherwise hide behind a second, unrelated connection.
    """
    try:
        pool = get_pool(database_url)
        raw_conn = pool.getconn()
    except _ACQUISITION_FAILURES as exc:
        logger.warning(
            "Connection pool unavailable for %s (%s: %s); "
            "using a direct connection for this request",
            _safe_target(database_url), type(exc).__name__, exc,
        )
        return psycopg2.connect(
            database_url,
            connect_timeout=connect_timeout,
            options=statement_timeout_option(),
        )
    return PooledConnectionWrapper(pool, raw_conn)


@contextmanager
def connection_context(
    database_url: str,
    connect_timeout: int = 10,
) -> Generator[Any, None, None]:
    """Context manager yielding a pooled connection and returning it on exit."""
    conn = get_pooled_connection(database_url, connect_timeout=connect_timeout)
    try:
        yield conn
    finally:
        conn.close()


def close_all_pools() -> None:
    """Close all active connection pools (called automatically on exit)."""
    with _LOCK:
        for url, pool in list(_POOLS.items()):
            try:
                pool.closeall()
            except Exception:
                pass
        _POOLS.clear()


atexit.register(close_all_pools)

