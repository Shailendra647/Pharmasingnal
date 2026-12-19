"""The security headers, and the template rules that keep the policy strict.

A Content-Security-Policy is only worth its bytes if the markup can satisfy it.
These tests pin both halves: the header value on pages, JSON and static files,
and the absence of inline script and inline handlers from every template — the
two things that would force 'unsafe-inline' back into script-src.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.api import create_app

TEMPLATES = Path(__file__).resolve().parents[2] / "app" / "templates"


@pytest.fixture()
def client():
    # Neither /styleguide nor /healthz reads the database: the unreachable URL
    # proves the headers do not depend on a working corpus.
    app = create_app(database_url="postgresql://localhost:59999/headers")
    app.config["TESTING"] = True
    return app.test_client()


def _directives(policy: str) -> dict[str, list[str]]:
    parsed = {}
    for part in policy.split(";"):
        tokens = part.split()
        if tokens:
            parsed[tokens[0]] = tokens[1:]
    return parsed


@pytest.fixture()
def page_headers(client):
    response = client.get("/styleguide")
    assert response.status_code == 200
    return response.headers


def test_content_security_policy_is_strict(page_headers):
    policy = page_headers["Content-Security-Policy"]
    directives = _directives(policy)
    # default-src 'self' is also the fallback for font-src, connect-src,
    # frame-src and manifest-src, so those are deliberately not written out.
    assert directives["default-src"] == ["'self'"]
    assert directives["script-src"] == ["'self'"], (
        "inline script would need 'unsafe-inline'; move it to a file instead"
    )
    assert directives["img-src"] == ["'self'", "data:"]
    assert directives["form-action"] == ["'self'"], "no fallback from default-src"
    assert directives["base-uri"] == ["'self'"], "no fallback from default-src"
    assert directives["style-src"] == ["'self'"], (
        "no inline styles anywhere; move them to a stylesheet class"
    )
    assert directives["object-src"] == ["'none'"]
    assert "unsafe-eval" not in policy
    assert "unsafe-inline" not in policy
    assert "http:" not in policy and "https:" not in policy and "*" not in policy
    for loosened in ("font-src", "connect-src", "frame-src", "manifest-src"):
        assert loosened not in directives, f"{loosened} would need a reason to exist"


def test_content_security_policy_has_no_inline_styles(page_headers):
    """Every template uses classes; the policy no longer needs 'unsafe-inline'.

    Pinned here so nobody re-introduces an inline style attribute and has to
    loosen the policy to make it render.
    """
    assert "'unsafe-inline'" not in _directives(page_headers["Content-Security-Policy"])["style-src"]


def test_no_template_uses_inline_styles():
    offenders = []
    for path in sorted(TEMPLATES.glob("*.html")):
        for match in re.finditer(r"\sstyle\s*=", path.read_text()):
            line = path.read_text()[: match.start()].count("\n") + 1
            offenders.append(f"{path.name}:{line}")
    assert offenders == [], offenders


def test_transport_security_and_permissions_policy(page_headers):
    hsts = page_headers["Strict-Transport-Security"]
    assert re.fullmatch(r"max-age=\d{7,}", hsts), hsts
    assert int(hsts.split("=")[1]) >= 15552000, "at least six months"
    assert "includeSubDomains" not in hsts, "the parent domain is not ours to pin"
    assert "preload" not in hsts

    permissions = page_headers["Permissions-Policy"]
    for feature in ("camera", "microphone", "geolocation", "payment", "usb"):
        assert f"{feature}=()" in permissions, feature
    # Chromium logs "Unrecognized feature" for these two, so they are out.
    assert "interest-cohort" not in permissions
    assert "browsing-topics" not in permissions


def test_headers_reach_api_and_static_assets(client):
    for path in ("/healthz", "/static/favicon.svg", "/favicon.ico"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "Content-Security-Policy" in response.headers, path
        assert "Strict-Transport-Security" in response.headers, path
        assert "Permissions-Policy" in response.headers, path


def test_headers_survive_an_error_page(client):
    response = client.get("/nope")
    assert response.status_code == 404
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["Strict-Transport-Security"].startswith("max-age=")


def test_styleguide_samples_load_from_a_file(client):
    """The one executed inline script in the app moved here; keep it out of the
    template, or script-src stops being 'self' alone."""
    html = client.get("/styleguide").get_data(as_text=True)
    assert "js/ds-styleguide.js" in html
    assert "window.DS.chart.line(" not in html


def test_no_template_uses_inline_script():
    offenders = []
    for path in sorted(TEMPLATES.glob("*.html")):
        for match in re.finditer(r"<script\b([^>]*)>", path.read_text()):
            if "src=" not in match.group(1):
                offenders.append(f"{path.name}: <script{match.group(1)}>")
    assert offenders == [], offenders


def test_no_template_uses_inline_event_handlers():
    offenders = []
    for path in sorted(TEMPLATES.glob("*.html")):
        for match in re.finditer(r"\son[a-z]+\s*=", path.read_text()):
            line = path.read_text()[: match.start()].count("\n") + 1
            offenders.append(f"{path.name}:{line}: {match.group(0).strip()}")
    assert offenders == [], offenders


def test_no_template_uses_javascript_urls():
    offenders = []
    for path in sorted(TEMPLATES.glob("*.html")):
        if re.search(r"javascript:", path.read_text(), re.IGNORECASE):
            offenders.append(path.name)
    assert offenders == [], offenders
