from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SAMPLES = PROJECT_ROOT / "data" / "samples"

# /api/investigate refuses to run without a signing secret (503 by design), so
# the suite sets one before any app is created. Rate limits are generous here:
# the tests that exercise throttling install their own limiter instead of
# leaning on the ambient budget.
os.environ.setdefault("INVESTIGATION_TOKEN_SECRET", "test-investigation-secret")
os.environ.setdefault("INVESTIGATE_RATE_PER_MINUTE", "600")
os.environ.setdefault("INVESTIGATE_BURST", "100")
os.environ.setdefault("INVESTIGATE_MAX_CONCURRENT", "4")


def _in_ci() -> bool:
    """True on a CI runner (GitHub Actions sets CI=true)."""
    return os.environ.get("CI", "").strip().lower() not in ("", "0", "false")


def require_database(message: str) -> None:
    """Database unavailable: skip on a developer machine, FAIL in CI.

    Every database-dependent test routes its "PostgreSQL is unreachable"
    branch through this helper (audit 2026-11-01, Phase A).

    Locally that is an environment gap — PostgreSQL simply is not running —
    so the test skips, exactly as before. In CI it is a broken gate: a skipped
    integration test is a green build that proved nothing, so the run fails
    loudly instead and names the cause. GitHub Actions sets CI=true for every
    job, and .github/workflows/tests.yml sets it explicitly as well.
    """
    if _in_ci():
        pytest.fail(
            f"CI requires PostgreSQL but it is unavailable — {message}",
            pytrace=False,
        )
    pytest.skip(message)


def admin_database_url(url: str) -> str:
    """The same connection pointed at PostgreSQL's `postgres` maintenance DB.

    Tests that create or drop a scratch database need an admin connection, and
    the obvious derivation — `url.rsplit("/", 1)[0] + "/postgres"` — is wrong
    for any DSN carrying a query string. A socket-based URL puts its host
    there (`postgresql:///db?host=/run/postgresql`), so the split lands inside
    the host path, the derived URL names a database after the socket
    directory, and the connect fails. Those tests then took their
    "PostgreSQL unavailable" branch and skipped — silently losing coverage on
    exactly the local setups many developers use.

    Rewrite the URI's path component instead, leaving host, port and query
    untouched. Keyword/value DSNs (`host=... dbname=...`) have no path to
    rewrite; the last `dbname=` value is replaced in place.
    """
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(url)
    if parsed.scheme:
        return urlunparse(parsed._replace(path="/postgres"))

    # Keyword/value DSN: rebuild it through psycopg2's own parser so quoting
    # and every other parameter survive.
    from psycopg2.extensions import parse_dsn

    def quoted(value: str) -> str:
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"

    parts = parse_dsn(url)
    parts["dbname"] = "postgres"
    return " ".join(f"{key}={quoted(value)}" for key, value in parts.items())


def scratch_database_url(dbname: str) -> str:
    """A database URL for `dbname` on the server TEST_DATABASE_URL points at.

    Tests that need a database of their own (an empty one, a rehearsal one)
    used to hardcode `postgresql://localhost:5432/...`. That silently skipped
    on any host where PostgreSQL listens on a Unix socket, which is a normal
    local setup. Deriving the URL keeps the server, port and socket directory
    the suite is configured for and changes only the database name.
    """
    from urllib.parse import urlparse, urlunparse

    from app.config import settings

    parsed = urlparse(settings.test_database_url())
    return urlunparse(parsed._replace(path=f"/{dbname}"))


FIXTURE_Q1 = SAMPLES / "fixture_2024q1"
FIXTURE_Q2 = SAMPLES / "fixture_2024q2"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def fixture_q1() -> Path:
    assert FIXTURE_Q1.exists(), f"missing fixture: {FIXTURE_Q1}"
    return FIXTURE_Q1


@pytest.fixture(scope="session")
def fixture_q2() -> Path:
    assert FIXTURE_Q2.exists(), f"missing fixture: {FIXTURE_Q2}"
    return FIXTURE_Q2


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Create + migrate the test database once per session.

    Skips the test session if PostgreSQL is unreachable (reported as skipped,
    never as passed).
    """
    import psycopg2

    from app.config import settings
    from scripts.create_databases import ensure_database
    from scripts.migrate import apply_migrations

    url = settings.test_database_url()
    try:
        ensure_database(url)
        apply_migrations(url)
        conn = psycopg2.connect(url)
        conn.autocommit = True
        with conn.cursor() as cur:
            for table in ("case_events", "case_drugs", "outcomes", "cases",
                          "signal_scores", "doc_chunks", "eval_results",
                          "eval_questions", "data_quality_reports",
                          "ingest_runs", "refresh_jobs",
                          "investigation_dossier_copies",
                          "label_products"):
                cur.execute(f"TRUNCATE {table} RESTART IDENTITY CASCADE")
        conn.close()
    except psycopg2.OperationalError as exc:
        require_database(f"PostgreSQL not available for integration tests: {exc}")
    return url
