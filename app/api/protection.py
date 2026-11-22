"""Protection for the investigation endpoint (/api/investigate).

That route runs the verified investigation workflow: several seconds of database
work per call. Open to the world, it is an amplifier — one loop of requests can
occupy a pooled connection at a time and make the corpus unusable for everyone
else. Three checks stand in front of it, in order of cost:

1. Auth. A page token: an HMAC over (drug, event, expiry), minted when a signal
   page renders and sent back in X-Investigation-Token. The token is only
   readable from the page HTML, and pages are not CORS-readable from another
   origin, so a foreign site cannot obtain one. The admin key is accepted too,
   for operators and for scripted use.

2. Rate limit. A per-client token bucket, so no single client can loop the
   endpoint regardless of how many tokens it holds.

3. Concurrency. A global in-flight cap: even many distinct clients cannot stack
   multi-second queries past the pool, they get a 503 with Retry-After instead.

A precomputed dossier (app/services/investigation_service.py) is answered
before both limits: it is an indexed read of data already computed at ingest,
so the signal page's automatic run costs neither a token nor a slot. The three
checks below apply to the requests that actually have to run the workflow.

Limits come from the environment (see .env.example) so a deployment can tune
them without a code change.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import secrets
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import NamedTuple

from app.config import settings

# Bound on the number of clients remembered for rate limiting: an attacker who
# rotates source addresses must not grow this map without limit.
_MAX_TRACKED_CLIENTS = 10_000


# ---------------------------------------------------------------------------
# page tokens
# ---------------------------------------------------------------------------

# A development install has to work with no configuration at all: the panel's
# first request would otherwise be a 503 that asks the reader to go and edit
# .env. So when no secret is configured and we are not in production, one is
# generated once and kept in the project's runtime directory (0600), so every
# process signs with the same key and tokens survive a restart. Production
# never falls back to this: an unset secret there means the endpoint is
# visibly disabled, not signed with a key nobody chose.
_dev_secret: str | None = None
_dev_secret_lock = threading.Lock()


def _dev_secret_path() -> Path:
    override = os.environ.get("INVESTIGATION_SECRET_FILE", "").strip()
    if override:
        return Path(override)
    return settings.PROJECT_ROOT / "data" / "processed" / ".investigation_secret"


def _local_dev_secret() -> str:
    """The generated development secret, created once on first use.

    The key is written to a private staging file and only then hard-linked into
    place. `os.link` fails if the name exists, so exactly one process publishes
    a key, and because the content is complete before the name appears no other
    process can read a half-written one — a loser of the race reads the
    winner's key immediately, with no polling and no restart. A file that is
    present but empty holds no key worth keeping (an older version's artifact,
    or a stray `touch`), so it is replaced atomically instead of disabling the
    endpoint until someone deletes it by hand.
    """
    global _dev_secret
    with _dev_secret_lock:
        if _dev_secret:
            return _dev_secret
        path = _dev_secret_path()
        try:
            _dev_secret = path.read_text(encoding="utf-8").strip()
            exists = True
        except FileNotFoundError:
            _dev_secret = ""
            exists = False
        if _dev_secret:
            return _dev_secret

        path.parent.mkdir(parents=True, exist_ok=True)
        fd, staging = tempfile.mkstemp(dir=str(path.parent),
                                       prefix=f"{path.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(secrets.token_hex(32) + "\n")
            if exists:
                os.replace(staging, path)   # empty file: nothing to protect
            else:
                try:
                    os.link(staging, path)  # atomic create-if-absent
                except FileExistsError:
                    pass    # another process published a complete key first
        finally:
            if os.path.exists(staging):
                os.unlink(staging)
        _dev_secret = path.read_text(encoding="utf-8").strip()
        return _dev_secret


def _secret() -> str:
    configured = settings.investigation_token_secret()
    if configured:
        return configured
    return "" if settings.is_production() else _local_dev_secret()


def is_enabled() -> bool:
    """Whether /api/investigate may run at all.

    False only in production with no secret configured; that case is answered
    with a 503 naming the variable instead of looking like a bad token.
    """
    return bool(_secret())


class SecretStatus(NamedTuple):
    """Where the signing key would come from, decided without writing.

    mode is one of:
      "configured"  — `source` names the variable that signs; nothing is
                      generated anywhere.
      "development" — no secret configured and not production: the endpoint
                      signs with the file at `path`, created on first use.
      "disabled"    — production with no secret: every call answers 503.
    """

    mode: str
    source: str = ""
    path: Path | None = None


def secret_status() -> SecretStatus:
    """Report how /api/investigate would sign, creating nothing.

    `is_enabled()` answers by calling `_secret()`, which generates the
    development secret on first use. Tools that promise to be read-only
    (scripts/doctor.py) ask this instead: it decides from the environment and
    the filesystem, so a report never leaves a key behind as a side effect.
    """
    if os.environ.get("INVESTIGATION_TOKEN_SECRET", "").strip():
        return SecretStatus("configured", "INVESTIGATION_TOKEN_SECRET")
    if os.environ.get("ADMIN_API_KEY", "").strip():
        return SecretStatus("configured",
                            "ADMIN_API_KEY (INVESTIGATION_TOKEN_SECRET is unset)")
    path = _dev_secret_path()
    if settings.is_production():
        return SecretStatus("disabled", path=path)
    return SecretStatus("development", path=path)


def _mac(secret: str, drug: str, event: str, expires: int) -> str:
    message = f"{drug.strip().upper()}|{event.strip().upper()}|{expires}"
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def mint_pair_token(drug: str, event: str, ttl_seconds: int | None = None,
                    now: float | None = None) -> str:
    """Return a token authorising one pair, or "" when the endpoint is off.

    Empty only in production with no secret configured; the page then renders
    a panel whose first request is answered with 503 and a message naming the
    missing variable. In development the token is always minted.
    """
    secret = _secret()
    if not secret:
        return ""
    ttl = ttl_seconds if ttl_seconds is not None else settings.investigate_token_ttl_seconds()
    expires = int((now if now is not None else time.time()) + ttl)
    return f"{expires}.{_mac(secret, drug, event, expires)}"


def verify_pair_token(token: str | None, drug: str, event: str,
                      now: float | None = None) -> bool:
    """True when `token` was minted for this pair and has not expired."""
    secret = _secret()
    if not secret or not token or "." not in token:
        return False
    expires_raw, _, signature = token.partition(".")
    try:
        expires = int(expires_raw)
    except ValueError:
        return False
    if expires < int(now if now is not None else time.time()):
        return False
    return hmac.compare_digest(signature, _mac(secret, drug, event, expires))


def is_authorized(supplied_admin_key: str | None, token: str | None,
                  drug: str, event: str) -> bool:
    configured = settings.admin_api_key()
    if configured and supplied_admin_key:
        if hmac.compare_digest(supplied_admin_key.strip(), configured):
            return True
    return verify_pair_token(token, drug, event)


# ---------------------------------------------------------------------------
# rate limiting
# ---------------------------------------------------------------------------

class RateLimiter:
    """Token bucket per client key.

    `per_minute` sets the refill rate and `burst` the depth: the first `burst`
    calls of an idle client succeed immediately, after which one call per
    60/per_minute seconds is available.
    """

    def __init__(self, per_minute: int, burst: int, clock=time.monotonic):
        self.per_minute = max(1, int(per_minute))
        self.burst = max(1, int(burst))
        self._clock = clock
        self._clients: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def consume(self, key: str) -> float | None:
        """None when the call is allowed, else seconds until it would be."""
        rate = self.per_minute / 60.0
        with self._lock:
            now = self._clock()
            tokens, last = self._clients.pop(key, (float(self.burst), now))
            tokens = min(float(self.burst), tokens + max(0.0, now - last) * rate)
            if tokens < 1.0:
                self._clients[key] = (tokens, now)
                self._trim()
                return (1.0 - tokens) / rate
            self._clients[key] = (tokens - 1.0, now)
            self._trim()
            return None

    def _trim(self) -> None:
        while len(self._clients) > _MAX_TRACKED_CLIENTS:
            self._clients.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._clients.clear()


class ConcurrencyGuard:
    """At most `limit` investigations in flight at once."""

    def __init__(self, limit: int):
        self.limit = max(1, int(limit))
        self._semaphore = threading.BoundedSemaphore(self.limit)

    def try_acquire(self) -> bool:
        return self._semaphore.acquire(blocking=False)

    def release(self) -> None:
        try:
            self._semaphore.release()
        except ValueError:  # released more times than acquired: never hide it
            raise


# ---------------------------------------------------------------------------
# per-app singletons (built once, rebuilt by tests via reset())
# ---------------------------------------------------------------------------

_limiter: RateLimiter | None = None
_guard: ConcurrencyGuard | None = None
_singletons_lock = threading.Lock()


def limiter() -> RateLimiter:
    global _limiter
    with _singletons_lock:
        if _limiter is None:
            _limiter = RateLimiter(settings.investigate_rate_per_minute(),
                                   settings.investigate_burst())
        return _limiter


def guard() -> ConcurrencyGuard:
    global _guard
    with _singletons_lock:
        if _guard is None:
            _guard = ConcurrencyGuard(settings.investigate_max_concurrent())
        return _guard


def reset() -> None:
    """Drop the cached limiter/guard. For tests that change the limits."""
    global _limiter, _guard
    with _singletons_lock:
        _limiter = None
        _guard = None


def client_key(request) -> str:
    """Rate-limit key for this request.

    `remote_addr` by default. Behind a reverse proxy every request shares the
    proxy's address, so the key has to come from the forwarded chain — but
    trusting that header when there is no proxy lets any client pick its own
    bucket. TRUST_PROXY_HEADERS=1 is therefore an explicit deployment decision,
    not a default.
    """
    trusted = os.environ.get("TRUST_PROXY_HEADERS", "").strip().lower() in (
        "1", "true", "yes")
    if trusted:
        forwarded = request.headers.get("X-Forwarded-For", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return request.remote_addr or "unknown"


def retry_after_header(seconds: float) -> dict[str, str]:
    return {"Retry-After": str(max(1, math.ceil(seconds)))}
