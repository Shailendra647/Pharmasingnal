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
