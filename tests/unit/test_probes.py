"""Orchestrator probes and the production server configuration.

/healthz is liveness (process is up, no database), /readyz is readiness (this
worker can actually serve a page, which means the database answers). Docker's
HEALTHCHECK and any load balancer read /readyz; a process supervisor restarts
on /healthz.

The gunicorn assertions pin the properties that make this a production config
rather than a rename of `app.run`: a non-sync worker class, workers and threads
both above one, a timeout above the slowest measured page, no preloading, and
the Dockerfile actually invoking gunicorn.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.api import create_app

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client():
    app = create_app(database_url="postgresql://localhost:5432/pharmasignal_mock")
    app.config["TESTING"] = True
    return app.test_client()


def test_liveness_does_not_touch_the_database(client, monkeypatch):
    """A database blip must not look like a dead process."""
    def explode(url):  # pragma: no cover - only runs on failure
        raise AssertionError("liveness probe queried the database")

    monkeypatch.setattr("app.repositories.system_repository.check_database",
                        explode)
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.get_json()["status"] == "ok"


def test_readiness_is_200_when_the_database_answers(client, monkeypatch):
    monkeypatch.setattr("app.repositories.system_repository.check_database",
                        lambda url: (True, None))
    res = client.get("/readyz")
    assert res.status_code == 200
    assert res.get_json() == {"status": "ready", "database": "ok"}


def test_readiness_is_503_when_the_database_is_unreachable(client, monkeypatch):
    monkeypatch.setattr("app.repositories.system_repository.check_database",
                        lambda url: (False, "OperationalError: connection refused"))
    res = client.get("/readyz")
    assert res.status_code == 503
    assert res.get_json()["status"] == "not ready"
    assert "refused" in res.get_json()["error"]


def test_probes_are_not_under_the_api_prefix(client):
    """/healthz and /readyz stay outside /api: they are infrastructure, not
    part of the public JSON contract."""
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code in (200, 503)


def _gunicorn_config():
    spec = importlib.util.spec_from_file_location(
        "pharmasignal_gunicorn_conf", ROOT / "gunicorn.conf.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gunicorn_runs_a_real_worker_class_not_the_dev_server(monkeypatch):
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("BIND", raising=False)
    conf = _gunicorn_config()
    assert conf.worker_class == "gthread"
    assert conf.workers >= 2
    assert conf.threads >= 2
    # A sync worker serves one request at a time; every page here blocks on
    # PostgreSQL, so sync would turn a slow page into a stalled worker.
    assert conf.worker_class != "sync"
    # /data-quality measures up to 54 s cold: never below the measured maximum.
    assert conf.timeout >= 60
    assert conf.graceful_timeout >= 10
    # Forking preloaded app state would share a connection pool across
    # processes, which is the one bug this config must not have.
    assert conf.preload_app is False
    assert conf.bind.endswith(":8000") or conf.bind.startswith("unix:")


def test_gunicorn_bind_follows_port_env(monkeypatch):
    monkeypatch.setenv("PORT", "9123")
    monkeypatch.delenv("BIND", raising=False)
    assert _gunicorn_config().bind == "0.0.0.0:9123"


def test_wsgi_entry_point_exposes_an_application():
    from wsgi import application

    assert application is not None
    # A real WSGI callable, not a Flask app subclass prototype.
    assert callable(application)


def test_dockerfile_serves_with_gunicorn_and_probes_readiness():
    text = (ROOT / "Dockerfile").read_text()
    assert "gunicorn" in text
    assert "wsgi:application" in text
    assert "HEALTHCHECK" in text and "/readyz" in text
    # No development server anywhere in the image definition.
    assert "flask run" not in text.lower()
    assert "app.run" not in text
    assert "USER app" in text  # runs unprivileged


def test_requirements_pin_a_production_server():
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    server = [l for l in lines if l.startswith("gunicorn")]
    assert server, "gunicorn must be pinned in requirements.txt"
    assert "==" in server[0]
