"""The test harness's own database-URL helpers (tests/conftest.py).

Deriving an admin or scratch URL by string surgery on the DSN made every test
that needed one skip itself when TEST_DATABASE_URL pointed at a Unix socket, so
these pin the property that matters: only the database name changes.
"""
from __future__ import annotations

from urllib.parse import urlparse


def test_the_admin_url_rewrites_only_the_database_name():
    from tests.conftest import admin_database_url

    url = "postgresql:///pharmasignal_test?host=/run/postgresql"
    assert admin_database_url(url) == "postgresql:///postgres?host=/run/postgresql"


def test_the_scratch_url_keeps_the_configured_server():
    from app.config import settings
    from tests.conftest import scratch_database_url

    original = urlparse(settings.test_database_url())
    scratch = urlparse(scratch_database_url("pharmasignal_scratch"))
    assert scratch.path == "/pharmasignal_scratch"
    assert (scratch.scheme, scratch.netloc, scratch.query) == (
        original.scheme, original.netloc, original.query)
