"""Central configuration (spec §53): environment variables, paths, scope.

All values come from environment / .env. `.env.example` documents the contract.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # dotenv optional at import time
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_QUARTERS = (
    "2024q1,2024q2,2024q3,2024q4,2025q1,2025q2,2025q3,2025q4"
)


def _path_from_env(name: str, default: str) -> Path:
    raw = os.environ.get(name, default)
    p = Path(raw)
    return p if p.is_absolute() else PROJECT_ROOT / p


# ---------------------------------------------------------------------------
# Database URL handling
# ---------------------------------------------------------------------------
# DATABASE_URL is a PostgreSQL connection URL, not a password and not a bare
# host. The running app passes it straight to libpq, so a wrong value used to
# surface as `invalid dsn: missing "=" after "<password>"` — which echoed the
# password in /readyz. Validation and redaction live here so the app, the
# migration runner and the doctor all reject the same bad shapes and never
# print the value.

LOCAL_DATABASE_URL = "postgresql://localhost:5432/pharmasignal"
LOCAL_TEST_DATABASE_URL = "postgresql://localhost:5432/pharmasignal_test"

_EXPECTED_SHAPE = "postgresql://USERNAME:PASSWORD@HOST/DATABASE_NAME"
_CREDENTIALS_RE = re.compile(r"://[^/@\s]*@")


class DatabaseConfigError(ValueError):
    """DATABASE_URL is missing or is not a PostgreSQL URL.

    The message never contains the configured value: it may be a password.
    """


def normalize_database_url(raw: str | None) -> str:
    """Return a validated `postgresql://...` URL, or raise DatabaseConfigError.

    Accepts `postgres://` and `postgresql://` URLs (with an optional port and
    query string, and the `?host=/path` form for a Unix socket). Rejects a
    bare value such as a password, quoted values, embedded whitespace, other
    schemes, and URLs with no host or no database name. The error message says
    what is wrong and never repeats the value.
    """
    if raw is None or not isinstance(raw, str):
        raise DatabaseConfigError(
            f"DATABASE_URL is not set. Set it to {_EXPECTED_SHAPE}.")
    value = raw.strip()
    if not value:
        raise DatabaseConfigError(
            f"DATABASE_URL is empty. Set it to {_EXPECTED_SHAPE}.")
    if value[0] in "\"'" or value[-1] in "\"'":
        raise DatabaseConfigError(
            "DATABASE_URL must not be wrapped in quotes. "
            f"Paste the URL itself: {_EXPECTED_SHAPE}.")
    if any(ch.isspace() for ch in value):
        raise DatabaseConfigError(
            "DATABASE_URL contains whitespace. It must be one URL on one line: "
            f"{_EXPECTED_SHAPE}.")
    scheme, sep, rest = value.partition("://")
    if not sep:
        raise DatabaseConfigError(
            "DATABASE_URL is not a PostgreSQL URL: it has no postgresql:// "
            "prefix. It looks like a bare value (for example a password). "
            f"Set it to {_EXPECTED_SHAPE}.")
    if scheme.lower() not in ("postgresql", "postgres"):
        raise DatabaseConfigError(
            "DATABASE_URL must use the postgresql:// scheme (postgres:// is "
            f"also accepted). Expected {_EXPECTED_SHAPE}.")
    if not rest:
        raise DatabaseConfigError(
            f"DATABASE_URL has no host or database. Expected {_EXPECTED_SHAPE}.")
    url = "postgresql://" + rest
    try:
        parts = urlsplit(url)
        parts.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        raise DatabaseConfigError(
            f"DATABASE_URL has an invalid port. Expected {_EXPECTED_SHAPE}.")
    query = parse_qs(parts.query)
    dbname = parts.path.lstrip("/")
    host = parts.hostname or ""
    if not dbname:
        raise DatabaseConfigError(
            "DATABASE_URL has no database name. "
            f"Expected {_EXPECTED_SHAPE}.")
    if not host and not (query.get("host") and query["host"][0]):
        raise DatabaseConfigError(
            "DATABASE_URL has no host. "
            f"Expected {_EXPECTED_SHAPE}.")
    return url


def display_database_url(url: str | None) -> str:
    """scheme://host[:port]/database for logs and error pages — no credentials."""
    if not url:
        return "(not set)"
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        if not host:
            query_host = parse_qs(parts.query).get("host", [""])[0]
            host = query_host or "(default host)"
        return f"{parts.scheme}://{host}/{parts.path.lstrip('/') or '?'}"
    except ValueError:
        return "(configured database)"


def _url_secrets(url: str | None) -> list[str]:
    """Strings from `url` that must never appear in a message (password etc.)."""
    if not url:
        return []
    secrets: list[str] = []
    try:
        parts = urlsplit(url)
    except ValueError:
        return []
    for token in (parts.password, unquote(parts.password) if parts.password else None):
        if token and len(token) >= 4 and token not in secrets:
            secrets.append(token)
    return secrets


def sanitize_database_error(exc: BaseException | str, url: str | None = None) -> str:
    """A one-line, client-safe description of a database failure.

    Removes the URL, any `user:password@` userinfo, and the configured
    password in clear or percent-decoded form. A malformed-DSN error is
    replaced by a fixed configuration message, because libpq quotes part of
    the bad value (the password) in its text.
    """
    if isinstance(exc, DatabaseConfigError):
        return f"Database configuration error: {exc}"
    text = str(exc)
    lowered = text.lower()
    invalid_dsn = (
        "invalid dsn" in lowered
        or 'missing "="' in lowered
        or "missing key/value separator" in lowered
        or "invalid uri" in lowered
        or "unrecognized configuration parameter" in lowered
        or "invalid connection option" in lowered
    )
    if invalid_dsn:
        return ("Database configuration error: DATABASE_URL is not a valid "
                "PostgreSQL URL. Use "
                f"{_EXPECTED_SHAPE}.")
    if url and url in text:
        text = text.replace(url, display_database_url(url))
    text = _CREDENTIALS_RE.sub("://***@", text)
    for secret in _url_secrets(url):
        text = text.replace(secret, "***")
    first_line = next((line.strip() for line in text.splitlines() if line.strip()),
                      "database error")
    name = type(exc).__name__ if isinstance(exc, BaseException) else "DatabaseError"
    return f"{name}: {first_line}"[:300]


def resolve_database_url(explicit: str | None = None) -> str:
    """The validated database URL for this process.

    An explicit argument wins (the app factory's seam and `--database-url`).
    Otherwise DATABASE_URL is required in production — there is no localhost
    fallback there — and optional in development, where the local default is
    used.
    """
    if explicit is not None:
        return normalize_database_url(explicit)
    return database_url()


@lru_cache(maxsize=1)
def database_url() -> str:
    raw = os.environ.get("DATABASE_URL")
    if raw is None or not raw.strip():
        if is_production():
            raise DatabaseConfigError(
                "DATABASE_URL is not set, and production has no local default. "
                f"Set it to the Internal Database URL: {_EXPECTED_SHAPE}.")
        raw = LOCAL_DATABASE_URL
    return normalize_database_url(raw)


@lru_cache(maxsize=1)
def test_database_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL") or LOCAL_TEST_DATABASE_URL
    return normalize_database_url(raw)


@lru_cache(maxsize=1)
def faers_data_path() -> Path:
    return _path_from_env("FAERS_DATA_PATH", "data/raw/FAERS")


@lru_cache(maxsize=1)
def processed_data_path() -> Path:
    return _path_from_env("PROCESSED_DATA_PATH", "data/processed")


@lru_cache(maxsize=1)
def faers_quarters() -> tuple[str, ...]:
    raw = os.environ.get("FAERS_QUARTERS", DEFAULT_QUARTERS)
    return tuple(q.strip().lower() for q in raw.split(",") if q.strip())


@lru_cache(maxsize=1)
def focus_drugs() -> tuple[str, ...]:
    """Deep-analysis focus drugs. NEVER used as the statistical background (spec §5)."""
    raw = os.environ.get(
        "FOCUS_DRUGS", "METFORMIN,IBUPROFEN,SERTRALINE,ATORVASTATIN,OMEPRAZOLE"
    )
    return tuple(d.strip().upper() for d in raw.split(",") if d.strip())


@lru_cache(maxsize=1)
def admin_api_key() -> str:
    """Shared secret for /api/admin/* routes. Empty disables them (503)."""
    return os.environ.get("ADMIN_API_KEY", "").strip()


@lru_cache(maxsize=1)
def investigation_token_secret() -> str:
    """Signing key for /api/investigate page tokens.

    Falls back to ADMIN_API_KEY so one secret covers both operator surfaces.
    Empty disables /api/investigate (503) rather than leaving it open.
    """
    return (os.environ.get("INVESTIGATION_TOKEN_SECRET", "").strip()
            or admin_api_key())


@lru_cache(maxsize=1)
def investigate_token_ttl_seconds() -> int:
    """How long a minted page token stays valid."""
    return int(os.environ.get("INVESTIGATE_TOKEN_TTL", "3600"))


@lru_cache(maxsize=1)
def investigate_rate_per_minute() -> int:
    """Sustained /api/investigate calls allowed per client per minute."""
    return int(os.environ.get("INVESTIGATE_RATE_PER_MINUTE", "10"))


@lru_cache(maxsize=1)
def investigate_burst() -> int:
    """How many /api/investigate calls a client may make back to back."""
    return int(os.environ.get("INVESTIGATE_BURST", "3"))


@lru_cache(maxsize=1)
def investigate_max_concurrent() -> int:
    """Investigations allowed in flight at once, across all clients."""
    return int(os.environ.get("INVESTIGATE_MAX_CONCURRENT", "2"))


def environment() -> str:
    return os.environ.get("ENVIRONMENT", "development")


def is_production() -> bool:
    """Production must be configured explicitly: nothing is generated there."""
    return environment().strip().lower() == "production"


def is_test_env() -> bool:
    return environment() == "test" or bool(os.environ.get("PHARMASIGNAL_TEST"))
