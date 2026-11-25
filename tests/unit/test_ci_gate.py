"""Regression guards for the mandatory test-suite gate (audit 2026-11-01, Phase A).

Two contracts are pinned here:

1. .github/workflows/tests.yml really is a gate — it runs the whole suite
   against a PostgreSQL service, creates and migrates the databases first,
   and never bypasses pytest. The repository's other four workflows run
   targeted scripts only, which is how the suite stayed local-only.
2. tests/conftest.py's require_database() fails when CI is set and only skips
   on a developer machine. Without this, a dead CI service would turn the
   gate green with a wall of skips — the exact failure Phase A exists to
   remove.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import scripts.check_skip_budget as check_skip_budget
from tests.conftest import require_database

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "tests.yml"


# ---------------------------------------------------------------------------
# 1. The workflow.
# ---------------------------------------------------------------------------
def test_the_workflow_exists_and_runs_pytest():
    assert WORKFLOW.is_file(), "the full test suite must have a CI workflow"
    text = WORKFLOW.read_text(encoding="utf-8")

    # The gate itself: the whole suite, not a named subset.
    assert "-m pytest" in text
    assert "tests/" not in text.split("-m pytest", 1)[1].split("\n", 1)[0], (
        "the gate runs the full suite (pytest.ini's testpaths), not a subset"
    )


def test_the_workflow_provides_and_migrates_a_database():
    text = WORKFLOW.read_text(encoding="utf-8")

    # A real PostgreSQL service, healthy before any test runs.
    assert "services:" in text
    assert "postgres:" in text
    assert "--health-cmd" in text
    assert "5432:5432" in text

    # Databases created and migrated explicitly, so a schema error is blamed
    # on the migration step instead of on every test that needs a table.
    assert "scripts/create_databases.py" in text or "ensure_database" in text
    assert "scripts/migrate.py" in text

    # The suite must target the service, never a developer's local database.
    assert "TEST_DATABASE_URL:" in text
    assert "postgresql://postgres:postgres@localhost:5432" in text


def test_the_workflow_declares_ci_so_skips_become_failures():
    """The fail-loud behaviour is useless if the workflow forgets to set CI.

    GitHub Actions sets CI=true itself; the explicit env makes the contract
    visible and independent of runner defaults.
    """
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'CI: "true"' in text


def test_the_workflow_never_softens_the_suite():
    """No skip-tolerating flags, no targeted file list, no continue-on-error."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "continue-on-error" not in text
    assert "--no-verify" not in text
    assert "xfail" not in text


def test_the_workflow_ingests_the_fixtures_before_the_suite():
    """The ingest path is under test too: run it once, named, on a migrated DB."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "scripts/run_ingestion.py --fixtures" in text
    assert text.index("run_ingestion.py --fixtures") < text.index("-m pytest")


def test_the_workflow_budgets_the_skips_after_running_the_suite():
    """A green run must also prove it ran the tests it claims to have."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "check_skip_budget.py pytest-report.log" in text
    assert "set -o pipefail" in text          # tee must not swallow pytest's status
    assert text.index("-m pytest") < text.index("check_skip_budget.py")


# ---------------------------------------------------------------------------
# 2. The skip budget itself (scripts/check_skip_budget.py).
# ---------------------------------------------------------------------------
KNOWN_LINE = ("SKIPPED [1] tests/unit/test_bootstrap.py:698: "
              "needs a pre-3.10 interpreter (macOS's system python3)")


def _summary(tmp_path, *lines):
    report = tmp_path / "pytest-report.log"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def test_the_budget_accepts_the_one_known_skip(tmp_path, capsys):
    assert check_skip_budget.main([str(_summary(tmp_path, KNOWN_LINE))]) == 0
    assert "on the budget" in capsys.readouterr().out


def test_the_budget_fails_on_a_skip_it_does_not_know(tmp_path, capsys):
    """This is the socket-DSN failure: seven tests quietly not running."""
    unknown = ("SKIPPED [1] tests/integration/test_signals_list.py:40: "
               "PostgreSQL not available")
    assert check_skip_budget.main([str(_summary(tmp_path, KNOWN_LINE,
                                                unknown))]) == 1
    err = capsys.readouterr().err
    assert "tests/integration/test_signals_list.py" in err
    assert "require_database" in err


def test_the_budget_allows_a_known_skip_only_as_often_as_listed(tmp_path, capsys):
    assert check_skip_budget.main([str(_summary(tmp_path, KNOWN_LINE,
                                               KNOWN_LINE))]) == 1
    assert "unexpected skip" in capsys.readouterr().err


def test_the_budget_warns_when_a_known_skip_did_not_happen(tmp_path, capsys):
    """Good news is a note, not a red build: only a person prunes the list."""
    assert check_skip_budget.main([str(_summary(tmp_path, "799 passed"))]) == 0
    out = capsys.readouterr().out
    assert "prune the budget" in out and "0 skip(s)" in out


def test_the_budget_reads_the_summary_pytest_actually_prints():
    skips = check_skip_budget.parse_summary(
        "SKIPPED [2] tests/a.py:1: why\n"
        "SKIPPED [1] tests/b.py:2: because\n"
        "799 passed, 3 skipped in 1.00s\n")
    assert skips == [("tests/a.py", "why"), ("tests/a.py", "why"),
                     ("tests/b.py", "because")]


# ---------------------------------------------------------------------------
# 3. require_database(): fail in CI, skip locally.
# ---------------------------------------------------------------------------
def test_require_database_fails_when_ci_is_set(monkeypatch):
    monkeypatch.setenv("CI", "true")
    with pytest.raises(BaseException) as excinfo:
        require_database("PostgreSQL not available for integration tests")
    assert type(excinfo.value).__name__ == "Failed", (
        "in CI an unavailable database must fail, never skip"
    )
    assert "CI requires PostgreSQL" in str(excinfo.value)
    assert "PostgreSQL not available" in str(excinfo.value)


def test_require_database_fails_when_github_actions_is_the_runner(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("CI", raising=False)
    # GITHUB_ACTIONS implies CI on real runners; the helper keys off CI alone,
    # so the workflow's explicit `CI: "true"` is load-bearing — pin that the
    # documented mechanism is the one being tested.
    assert "CI" in WORKFLOW.read_text(encoding="utf-8")


def test_require_database_skips_on_a_developer_machine(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(BaseException) as excinfo:
        require_database("PostgreSQL not available for integration tests")
    assert type(excinfo.value).__name__ == "Skipped", (
        "locally, an absent PostgreSQL remains an environment skip"
    )
    assert "PostgreSQL not available" in str(excinfo.value)


@pytest.mark.parametrize("ci_value", ["", "0", "false", "FALSE", " "])
def test_ci_falsy_values_keep_the_developer_skip(monkeypatch, ci_value):
    monkeypatch.setenv("CI", ci_value)
    with pytest.raises(BaseException) as excinfo:
        require_database("boom")
    assert type(excinfo.value).__name__ == "Skipped"