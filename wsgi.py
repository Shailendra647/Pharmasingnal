"""WSGI entry point — the application gunicorn imports.

    gunicorn --config gunicorn.conf.py wsgi:application

Flask's development server (scripts/run_api.py, `app.run`) is for local work
only: single process, no timeouts, no worker supervision. This module is what
a production server loads, and it does nothing beyond building the app, so the
worker's import stays cheap while --preload is off and each worker gets its own
process-local caches and connection pool.
"""
from __future__ import annotations

from app.api import create_app

application = create_app()
