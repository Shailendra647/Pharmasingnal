"""Design-system reference page (Phase 2).

The /styleguide page is the contract for the rebuilt UI, so it is tested like
one: it must render without a database, stay out of search indexes, document
every verdict state, and load nothing from the network.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.api import create_app

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"
CSS_DIR = STATIC / "css"


@pytest.fixture()
def client():
    # The styleguide reads no database; the unreachable URL proves it.
    app = create_app(database_url="postgresql://localhost:59999/styleguide")
    app.config["TESTING"] = True
    return app.test_client()


def test_styleguide_renders_without_a_database(client):
    res = client.get("/styleguide")
    assert res.status_code == 200
    assert res.mimetype == "text/html"


def test_styleguide_is_excluded_from_indexing(client):
    res = client.get("/styleguide")
    assert "noindex" in res.headers.get("X-Robots-Tag", "")
    html = res.get_data(as_text=True)
    assert re.search(r'<meta name="robots" content="noindex', html)


def test_styleguide_loads_the_design_system(client):
    html = client.get("/styleguide").get_data(as_text=True)
    for asset in ("tokens.css", "base.css", "components.css"):
        # the href carries the file's mtime so a cached sheet is never reused
        assert re.search(rf'/static/css/{re.escape(asset)}\?v=\d+"', html), asset
        assert (CSS_DIR / asset).is_file()
    for script in ("ds-charts.js", "ds.js"):
        assert f'/static/js/{script}' in html
        assert (STATIC / "js" / script).is_file()


def test_styleguide_documents_every_verdict_state(client):
    html = client.get("/styleguide").get_data(as_text=True)
    for modifier, label in (
        ("consistent", "Consistent across quarters"),
        ("review", "Review as possibly confounded"),
        ("artifact", "Reporting pattern artifact"),
        ("insufficient", "Insufficient evidence"),
    ):
        assert f"ds-verdict--{modifier}" in html
        assert label in html


def test_styleguide_documents_states_and_components(client):
    html = client.get("/styleguide").get_data(as_text=True)
    for marker in (
        'class="ds-table"',
        "ds-skeleton",
        "ds-state--error",
        "ds-dfn__pop",
        "ds-statline",
        "ds-disclosure",
        'class="ds-skip"',
    ):
        assert marker in html, f"styleguide does not show {marker}"


def test_styleguide_makes_no_external_requests(client):
    html = client.get("/styleguide").get_data(as_text=True)
    external = re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
    assert external == [], f"styleguide loads remote assets: {external}"


def test_styleguide_assets_are_served(client):
    """Flask must serve the new stylesheets and scripts, not just name them."""
    for path in (
        "/static/css/tokens.css",
        "/static/css/base.css",
        "/static/css/components.css",
        "/static/js/ds-charts.js",
        "/static/js/ds.js",
    ):
        res = client.get(path)
        assert res.status_code == 200, path
        assert len(res.get_data()) > 1000, path


def test_styleguide_is_not_in_the_navigation(client):
    """It is a reference page, not a destination: no nav link may point at it."""
    for template in (Path(__file__).resolve().parents[2] / "app" / "templates").glob("*.html"):
        if template.name == "styleguide.html":
            continue
        assert 'href="/styleguide"' not in template.read_text(encoding="utf-8"), template.name
