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
import threading
import time
from collections import OrderedDict

from app.config import settings

# Bound on the number of clients remembered for rate limiting: an attacker who
# rotates source addresses must not grow this map without limit.
_MAX_TRACKED_CLIENTS = 10_000


# ---------------------------------------------------------------------------
# page tokens
# ---------------------------------------------------------------------------

def _secret() -> str:
    return settings.investigation_token_secret()


def _mac(secret: str, drug: str, event: str, expires: int) -> str:
    message = f"{drug.strip().upper()}|{event.strip().upper()}|{expires}"
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def mint_pair_token(drug: str, event: str, ttl_seconds: int | None = None,
                    now: float | None = None) -> str:
    """Return a token authorising one pair, or "" when no secret is set.

    An empty result is not an error the caller has to handle: the endpoint
    refuses to run without a secret, so the page simply renders a panel whose
    first request is answered with 503 and a message naming the missing
    variable.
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
