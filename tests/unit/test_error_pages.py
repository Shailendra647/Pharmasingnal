"""QA: every failure a reader can reach lands inside the product shell.

A recruiter following a case-file link, a crawler hitting a wrong slug and a
misconfigured client POSTing to a GET page all used to receive 66 bytes of
Werkzeug default. These pin the behaviour that replaced it, and the two things
that must not regress with it: the API keeps answering JSON, and an error page
never touches the database (the database may be why the page failed).
"""
from __future__ import annotations

import re
from unittest.mock import patch

import pytest
from werkzeug.middleware.proxy_fix import ProxyFix

from app.api import create_app


@pytest.fixture()
def client(test_db_url):
    app = create_app(database_url=test_db_url)
    app.config["TESTING"] = True
    return app.test_client()


def _text(response) -> str:
    return re.sub(r"\s+", " ", response.get_data(as_text=True))


def test_unknown_page_is_the_styled_shell(client):
    response = client.get("/drugs/ZZ-NOT-A-DRUG")
    assert response.status_code == 404
    body = _text(response)
    assert "<title>404 Page not found — PharmaSignal</title>" in body
    assert 'class="ds-masthead"' in body
    assert "Find what you were looking for" in body
    assert 'action="/signals"' in body
    assert "How to read this" not in body


def test_error_page_never_reads_the_corpus(client):
    """Rendering the failure must not repeat the work that failed."""
    with patch("app.api._signal_service") as factory:
        response = client.get("/nope")
        factory.assert_not_called()
    assert response.status_code == 404


def test_api_404_stays_json(client):
    response = client.get("/api/nope")
    assert response.status_code == 404
    assert response.is_json
    assert response.get_json()["status"] == "error"


def test_method_not_allowed_is_styled_and_keeps_allow(client):
    response = client.post("/drugs/ZZ-NOT-A-DRUG")
    assert response.status_code == 405
    assert "Allow" in response.headers
    assert "Method Not Allowed" in _text(response)


def test_error_page_falls_back_when_the_template_is_broken(client, monkeypatch):
    """A broken template must not turn a 404 into a 500."""
    import app.api as api_module

    def explode(*args, **kwargs):
        raise RuntimeError("template failed")

    monkeypatch.setattr(api_module, "render_template", explode)
    response = client.get("/nope")
    assert response.status_code == 404
    assert "404 Page not found" in response.get_data(as_text=True)


@pytest.mark.parametrize("path", [
    "/drugs/%00",
    "/events/%00",
    "/signals?drug=%00",
    "/signals?event=%00",
    "/api/drugs/%00",
    "/api/search/drugs?q=%00",
    "/api/search/events?q=%00",
    "/api/signals?drug=%00",
])
def test_nul_byte_is_a_400_not_a_500(client, path):
    """psycopg2 refuses to send a NUL, and that ValueError surfaced as a 500
    from every read that passed user text to SQL."""
    response = client.get(path)
    assert response.status_code == 400, path


def test_nul_byte_in_a_json_body_is_a_400(client):
    response = client.post("/api/investigate", json={"drug": "A\x00B", "event": "C"})
    assert response.status_code == 400
    assert response.is_json


def test_proxy_fix_is_opt_in(test_db_url, monkeypatch):
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    assert not isinstance(create_app(database_url=test_db_url).wsgi_app, ProxyFix)

    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    app = create_app(database_url=test_db_url)
    assert isinstance(app.wsgi_app, ProxyFix)
    # The permalink must follow the public scheme and host, not the container's.
    assert app.wsgi_app.x_proto == 1
    assert app.wsgi_app.x_host == 1
