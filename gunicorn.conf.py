"""Gunicorn configuration for PharmaSignal.

    gunicorn --config gunicorn.conf.py wsgi:application

Why these settings, in order of how much they matter:

* **gthread, not sync.** Every request blocks on PostgreSQL. A sync worker
  serves one request at a time, so a 2-second signal page would hold a whole
  worker; threads let one process keep several page renders in flight while
  waiting on the database.

* **timeout above the slowest page.** A cold signal page measures 8–19 s and
  /data-quality up to 54 s on the current corpus. Gunicorn's 30 s default
  would kill legitimately slow renders mid-response; 90 s leaves room without
  letting a wedged request hold a thread forever.

* **max_requests.** The app keeps a psycopg2 pool and parsed reference data in
  process memory. Recycling each worker after a bounded number of requests
  caps any slow leak at the cost of a cold cache once in a while.

* **No --preload.** Each worker builds its own thread-safe connection pool and
  caches on first use. Preloading then forking would copy the master's
  pre-fork state into every child and invites a connection shared across
  processes, which is the one bug this configuration must not have.

That last point also sets the connection budget: each worker keeps its own
pool, so total connections to PostgreSQL are
`workers × DB_POOL_MAX` (default 10). Keep that under the server's
max_connections, and remember /api/investigate also holds a connection for the
duration of a call.

Everything is overridable from the environment: the right worker count depends
on the machine, and hard-coding it would make one deployment's tuning another's
ceiling.
"""
from __future__ import annotations

import multiprocessing
import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# --- where ---------------------------------------------------------------
# BIND wins if set (e.g. "unix:/run/gunicorn.sock"); otherwise PORT, then 8000,
# which is what the Dockerfile exposes and its HEALTHCHECK probes.
_port = os.environ.get("PORT") or "8000"
bind = os.environ.get("BIND") or f"0.0.0.0:{_port}"

# --- workers -------------------------------------------------------------
# Two workers on a small box, four on a large one; threads carry the
# concurrency because the work is I/O-bound.
workers = _int("WEB_CONCURRENCY", min(4, max(2, multiprocessing.cpu_count() // 2)))
worker_class = "gthread"
threads = _int("WEB_THREADS", 4)

# /data-quality measures 3 s warm and up to 54 s cold on the current corpus,
# so a 30 s default would kill legitimate responses. Raise this only with a
# measurement; killing a worker mid-response shows the reader a 502.
#
# This is the outer bound, not the first one: every web connection also carries
# a PostgreSQL statement_timeout (DB_STATEMENT_TIMEOUT_MS, default 60 s — see
# app/repositories/pool.py) so the database cancels a runaway query and the
# request answers 503 before gunicorn would kill the worker. Keep the two in
# that order when changing either.
timeout = _int("WEB_TIMEOUT", 90)
graceful_timeout = _int("WEB_GRACEFUL_TIMEOUT", 30)  # finish in-flight pages on deploy
keepalive = _int("WEB_KEEPALIVE", 5)

# Each worker builds its own app state; never fork it from the master.
preload_app = False

max_requests = _int("WEB_MAX_REQUESTS", 2000)
max_requests_jitter = _int("WEB_MAX_REQUESTS_JITTER", 200)

# Worker heartbeat lives in /dev/shm where available: a busy container with a
# slow disk can otherwise make gunicorn believe a healthy worker is stuck.
worker_tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else None

# --- logging -------------------------------------------------------------
# Logs to stdout/stderr so the container runtime collects them.
accesslog = os.environ.get("ACCESS_LOG", "-")
errorlog = os.environ.get("ERROR_LOG", "-")
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
access_log_format = ('%(h)s %(l)s %(u)s "%(r)s" %(s)s %(b)s %(L)ss '
                     '"%(a)s"')

# --- proxy / security ----------------------------------------------------
# Only trust X-Forwarded-* from a local reverse proxy. Set
# FORWARDED_ALLOW_IPS to the proxy address when it is not loopback, and pair it
# with TRUST_PROXY_HEADERS=1 for the app's own rate limiting (see
# app/api/protection.py) so both layers agree on the client address.
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")
proxy_allow_ips = forwarded_allow_ips
