"""DATABASE_URL validation, production fail-fast, and secret-free errors.

The production incident this pins: DATABASE_URL held a bare password, libpq
answered `invalid dsn: missing "=" after "<password>"`, and /readyz echoed
that text to anyone. These tests lock in three properties:

* a valid PostgreSQL URL (postgres:// or postgresql://) is accepted and
  normalized; a bare value, quoted value, or one with whitespace is rejected
  with a message that never contains the value;
* production has no localhost fallback and refuses to build the app without a
  valid DATABASE_URL;
* /readyz, /api/health and scripts/migrate.py never print the password.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.api import create_app
from app.config import settings

ROOT = Path(__file__).resolve().parents[2]
# Synthetic sample data only. Never paste a real password into a test.
FAKE_SECRET = "not-a-real-password-000000000000"
BARE_PASSWORD_URL = f"postgresql://pharmasignal_db_user:{FAKE_SECRET}@dpg-example-a/pharmasignal_db"


@pytest.fixture(autouse=True)
def _clear_url_caches():
    settings.database_url.cache_clear()
    settings.test_database_url.cache_clear()
    yield
    settings.database_url.cache_clear()
    settings.test_database_url.cache_clear()


# ---------------------------------------------------------------------------
# normalize_database_url
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("postgresql://u:p@host/db",
     "postgresql://u:p@host/db"),
    ("postgres://u:p@host:5432/db",
     "postgresql://u:p@host:5432/db"),
    ("  postgresql://u:p@host/db?sslmode=require  ",
     "postgresql://u:p@host/db?sslmode=require"),
    ("postgresql://postgres@/pharmasignal?host=/run/postgresql",
     "postgresql://postgres@/pharmasignal?host=/run/postgresql"),
])
def test_valid_urls_are_normalized(raw, expected):
    assert settings.normalize_database_url(raw) == expected


@pytest.mark.parametrize("raw", [
    FAKE_SECRET,                                   # bare password
    f"pharmasignal_db_user:{FAKE_SECRET}@host/db",  # missing scheme
    "mysql://u:p@host/db",                          # wrong scheme
    '"postgresql://u:p@host/db"',                   # quoted
    "'postgresql://u:p@host/db'",                   # quoted
    "postgresql://u:p@host/db extra",               # whitespace inside
    "postgresql://u:p@host/db\nother",
    "postgresql://u:p@host/",                       # no database name
    "postgresql://u:p@host",                        # no database name
    "postgresql://u:p@host:notaport/db",            # invalid port
    "postgresql://",                                # nothing after scheme
    "postgresql:///db",                             # no host and no ?host=
    "",                                             # empty
    None,                                           # missing
])
def test_invalid_values_are_rejected_without_echoing_them(raw):
    with pytest.raises(settings.DatabaseConfigError) as caught:
        settings.normalize_database_url(raw)
    message = str(caught.value)
    assert FAKE_SECRET not in message
    # The expected-shape hint legitimately contains the bare scheme.
    if raw and raw.strip() != "postgresql://":
        assert raw.strip() not in message


def test_bare_password_error_names_the_expected_shape():
    with pytest.raises(settings.DatabaseConfigError) as caught:
        settings.normalize_database_url(FAKE_SECRET)
    message = str(caught.value)
    assert "postgresql://" in message
    assert "password" in message.lower()


# ---------------------------------------------------------------------------
# Settings resolution
# ---------------------------------------------------------------------------

def test_development_falls_back_to_the_local_default(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    assert settings.database_url() == settings.LOCAL_DATABASE_URL


def test_production_requires_database_url(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(settings.DatabaseConfigError) as caught:
        settings.database_url()
    assert "not set" in str(caught.value)


def test_production_rejects_the_bare_password(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", FAKE_SECRET)
    with pytest.raises(settings.DatabaseConfigError) as caught:
        settings.database_url()
    assert FAKE_SECRET not in str(caught.value)


def test_production_accepts_a_postgres_scheme_url(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pw@db.internal:5432/app")
    assert settings.database_url() == "postgresql://user:pw@db.internal:5432/app"


# ---------------------------------------------------------------------------
# create_app
# ---------------------------------------------------------------------------

def test_create_app_rejects_a_bare_password_without_leaking_it():
    with pytest.raises(settings.DatabaseConfigError) as caught:
        create_app(database_url=FAKE_SECRET)
    assert FAKE_SECRET not in str(caught.value)


def test_create_app_fails_in_production_with_a_bad_url(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", FAKE_SECRET)
    with pytest.raises(settings.DatabaseConfigError) as caught:
        create_app()
    assert FAKE_SECRET not in str(caught.value)


def test_create_app_accepts_postgres_scheme():
    app = create_app(database_url="postgres://user:pw@localhost:5432/pharmasignal_mock")
    assert app.config["DATABASE_URL"].startswith("postgresql://")


# ---------------------------------------------------------------------------
# Error sanitization and probes
# ---------------------------------------------------------------------------

def test_check_database_sanitizes_libpq_invalid_dsn():
    from app.repositories.system_repository import check_database

    ok, error = check_database(FAKE_SECRET)
    assert ok is False
    assert FAKE_SECRET not in error
    assert "configuration error" in error.lower()


def test_sanitize_removes_userinfo_password_and_exact_url():
    raw = (f"connection to server failed: password authentication failed "
           f"for user u ({BARE_PASSWORD_URL})")
    cleaned = settings.sanitize_database_error(RuntimeError(raw), BARE_PASSWORD_URL)
    assert FAKE_SECRET not in cleaned
    assert "u:p" not in cleaned
    # The exact URL is replaced by its credential-free display form.
    assert "postgresql://dpg-example-a/pharmasignal_db" in cleaned


def test_readyz_never_returns_the_password():
    app = create_app(database_url=BARE_PASSWORD_URL.replace("dpg-example-a", "127.0.0.1:59999"))
    app.config["TESTING"] = True
    res = app.test_client().get("/readyz")
    assert res.status_code == 503
    body = res.get_data(as_text=True)
    assert res.get_json()["status"] == "not ready"
    assert FAKE_SECRET not in body
    assert "pharmasignal_db_user" not in body


def test_health_api_never_returns_the_password():
    app = create_app(database_url=BARE_PASSWORD_URL.replace("dpg-example-a", "127.0.0.1:59999"))
    app.config["TESTING"] = True
    res = app.test_client().get("/api/health")
    assert res.status_code == 503
    body = res.get_data(as_text=True)
    assert FAKE_SECRET not in body


# ---------------------------------------------------------------------------
# Migration runner
# ---------------------------------------------------------------------------

def test_migrate_cli_rejects_bare_password_without_echoing_it(monkeypatch, capsys):
    from scripts import migrate

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", FAKE_SECRET)
    assert migrate.main([]) == 2
    captured = capsys.readouterr()
    assert FAKE_SECRET not in captured.err
    assert FAKE_SECRET not in captured.out
    assert "postgresql://" in captured.err


def test_migrate_cli_sanitizes_connection_errors(monkeypatch, capsys):
    from scripts import migrate

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secretpw@127.0.0.1:59999/app")
    assert migrate.main([]) == 1
    captured = capsys.readouterr()
    assert "secretpw" not in captured.err
    assert "database error" in captured.err


# ---------------------------------------------------------------------------
# Render Blueprint stays consistent with the real database
# ---------------------------------------------------------------------------

def test_render_blueprint_matches_the_real_database_identifiers():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "databaseName: pharmasignal_db" in text
    assert "user: pharmasignal_db_user" in text
    assert "name: pharmasignal-db" in text
    assert "property: connectionString" in text
    assert "databaseName: pharmasignal\n" not in text
    assert "user: pharmasignal\n" not in text
    # Free plan by choice: 1 GB storage, expires after 30 days. The full
    # corpus (~15 GB) is not requested by the Blueprint. A large load needs
    # the paid plan documented in the README and in the file comments.
    assert "plan: free" in text
    assert "diskSizeGB" not in text
