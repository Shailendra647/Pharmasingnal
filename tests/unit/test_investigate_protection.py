"""/api/investigate is expensive, so it is gated.

Three layers, each tested on its own and then through the route:
  * a page token (HMAC over drug + event + expiry) or the admin key,
  * a per-client token bucket,
  * a global in-flight cap.

The route tests stub the workflow itself: what is under test is whether a
request reaches it at all, not what it computes.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.api import create_app, protection
from app.api.protection import (
    ConcurrencyGuard,
    RateLimiter,
    mint_pair_token,
    verify_pair_token,
)
from app.config import settings
from app.services.investigation_service import Dossier

DRUG, EVENT = "ATORVASTATIN", "RHABDOMYOLYSIS"
FAKE_REPORT = {"drug": DRUG, "event": EVENT, "status": "VERIFIED"}


def _clear_settings_cache() -> None:
    for fn in (settings.investigation_token_secret,
               settings.investigate_rate_per_minute,
               settings.investigate_burst,
               settings.investigate_max_concurrent,
               settings.investigate_token_ttl_seconds,
               settings.admin_api_key):
        fn.cache_clear()


@pytest.fixture(autouse=True)
def clean_limits(monkeypatch):
    monkeypatch.setenv("INVESTIGATION_TOKEN_SECRET", "test-investigation-secret")
    monkeypatch.setenv("INVESTIGATE_RATE_PER_MINUTE", "600")
    monkeypatch.setenv("INVESTIGATE_BURST", "100")
    monkeypatch.setenv("INVESTIGATE_MAX_CONCURRENT", "4")
    _clear_settings_cache()
    protection.reset()
    yield
    protection.reset()


@pytest.fixture()
def client():
    app = create_app(database_url=settings.test_database_url())
    app.config["TESTING"] = True
    return app.test_client()


def _call(client, headers=None, **kwargs):
    """Hit the route with the workflow stubbed out."""
    conn = MagicMock()
    with patch("app.repositories.pool.get_pooled_connection", return_value=conn), \
         patch("app.agents.investigation.InvestigationWorkflow.run",
               return_value=FAKE_REPORT):
        return client.get(f"/api/investigate?drug={DRUG}&event={EVENT}",
                          headers=headers or {}, **kwargs)


# ---------------------------------------------------------------------------
# tokens
# ---------------------------------------------------------------------------
def test_token_authorises_its_own_pair_only():
    token = mint_pair_token(DRUG, EVENT, ttl_seconds=60)
    assert verify_pair_token(token, DRUG, EVENT)
    assert not verify_pair_token(token, DRUG, "PRURITUS")
    assert not verify_pair_token(token, "DUPIXENT", EVENT)


def test_token_case_folds_like_the_workflow():
    token = mint_pair_token("atorvastatin", "rhabdomyolysis", ttl_seconds=60)
    assert verify_pair_token(token, DRUG, EVENT)


def test_expired_token_is_refused():
    token = mint_pair_token(DRUG, EVENT, ttl_seconds=60, now=1_000_000)
    assert not verify_pair_token(token, DRUG, EVENT, now=1_000_061)


def test_tampered_token_is_refused():
    token = mint_pair_token(DRUG, EVENT, ttl_seconds=60)
    expires, _, signature = token.partition(".")
    flipped = ("0" if signature[0] != "0" else "1") + signature[1:]
    assert not verify_pair_token(f"{expires}.{flipped}", DRUG, EVENT)
    assert not verify_pair_token(f"{int(expires) + 600}.{signature}", DRUG, EVENT)
    assert not verify_pair_token("not-a-token", DRUG, EVENT)


def test_production_without_a_secret_disables_the_endpoint(client, monkeypatch):
    monkeypatch.delenv("INVESTIGATION_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    _clear_settings_cache()
    protection.reset()
    res = _call(client, headers={"X-Investigation-Token": "whatever"})
    assert res.status_code == 503
    assert "INVESTIGATION_TOKEN_SECRET" in res.get_json()["message"]


def test_development_generates_a_local_secret(tmp_path, monkeypatch):
    """A dev install works with no .env edit: one generated, reused secret."""
    secret_file = tmp_path / "secret"
    monkeypatch.setenv("INVESTIGATION_SECRET_FILE", str(secret_file))
    monkeypatch.delenv("INVESTIGATION_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(protection, "_dev_secret", None)
    _clear_settings_cache()
    protection.reset()

    token = mint_pair_token(DRUG, EVENT, ttl_seconds=60)
    assert token
    assert verify_pair_token(token, DRUG, EVENT)
    assert secret_file.is_file()

    # A second read (another process, another request) reuses the same file.
    stored = secret_file.read_text().strip()
    assert len(stored) == 64
    monkeypatch.setattr(protection, "_dev_secret", None)
    again = mint_pair_token(DRUG, EVENT, ttl_seconds=60)
    assert verify_pair_token(again, DRUG, EVENT)
    assert secret_file.read_text().strip() == stored


def test_a_leftover_empty_secret_file_is_replaced(tmp_path, monkeypatch):
    """An empty file holds no key, so it must not disable the endpoint."""
    secret_file = tmp_path / ".investigation_secret"
    secret_file.write_text("")
    monkeypatch.setenv("INVESTIGATION_SECRET_FILE", str(secret_file))
    monkeypatch.delenv("INVESTIGATION_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(protection, "_dev_secret", None)
    _clear_settings_cache()
    protection.reset()

    token = mint_pair_token(DRUG, EVENT, ttl_seconds=60)
    assert verify_pair_token(token, DRUG, EVENT)
    assert len(secret_file.read_text().strip()) == 64
    assert secret_file.stat().st_mode & 0o777 == 0o600
    # The staging file is gone: the key is the only thing left behind.
    assert [path.name for path in tmp_path.iterdir()] == [secret_file.name]


# A cold interpreter that waits for the parent's go file, then holds its key
# generation for `stagger` seconds. The hold is what makes the race real: by
# the time the first process publishes, the second has already read the path as
# missing and is inside its own publish step. Without it the loser could simply
# arrive after the winner finished, which proves nothing.
_COLD_START_CHILD = r'''
import os
import sys
import time

from app.api import protection

ready_path, go_path, stagger = sys.argv[1], sys.argv[2], float(sys.argv[3])
open(ready_path, "w").close()
deadline = time.time() + 30
while not os.path.exists(go_path) and time.time() < deadline:
    time.sleep(0.001)

real_token_hex = protection.secrets.token_hex

def staggered(nbytes):
    time.sleep(stagger)
    return real_token_hex(nbytes)

protection.secrets.token_hex = staggered

print(protection._local_dev_secret())
'''


def test_two_cold_processes_agree_on_one_key_and_leave_no_staging(tmp_path):
    """The create race, with real processes on a real filesystem.

    `_local_dev_secret` publishes the key by hard-linking a complete staging
    file: exactly one process wins the link, and the loser must read that same
    key rather than a half-written one. Neither may leave a staging file
    behind, or a later reader would find a second, different key on disk.

    Skips where the regression cannot be exercised: no second interpreter to
    start, or no hard links on this filesystem.
    """
    import os
    import subprocess
    import sys
    import time

    if not hasattr(os, "link"):
        pytest.skip("os.link is unavailable on this platform")

    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    secret_file = secrets_dir / ".investigation_secret"

    # Prove hard links work here before asking the children to publish a key.
    probe = tmp_path / "link-probe"
    probe.write_text("x")
    try:
        os.link(probe, tmp_path / "link-probe-2")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"hard links are not available here: {exc}")
    finally:
        for path in (probe, tmp_path / "link-probe-2"):
            path.unlink(missing_ok=True)

    env = os.environ.copy()
    env.update({
        "INVESTIGATION_SECRET_FILE": str(secret_file),
        "ENVIRONMENT": "development",
        "PYTHONPATH": str(settings.PROJECT_ROOT),
    })
    env.pop("INVESTIGATION_TOKEN_SECRET", None)
    env.pop("ADMIN_API_KEY", None)

    sync = tmp_path / "sync"
    sync.mkdir()
    go = sync / "go"
    try:
        children = [
            subprocess.Popen(
                [sys.executable, "-c", _COLD_START_CHILD,
                 str(sync / f"ready-{n}"), str(go), str(stagger)],
                cwd=str(settings.PROJECT_ROOT), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            # One publishes first, the other second: a fixed order, not a
            # coin flip, so the loser's behaviour is deterministic.
            for n, stagger in ((1, 0.2), (2, 0.5))
        ]
    except OSError as exc:      # no second interpreter available here
        pytest.skip(f"cannot start a second interpreter: {exc}")

    # Both are parked just before the secret call; release them together.
    deadline = time.time() + 30
    while time.time() < deadline and len(list(sync.glob("ready-*"))) < 2:
        time.sleep(0.005)
    go.write_text("")

    outputs = [child.communicate(timeout=60) for child in children]
    for child, (_, stderr) in zip(children, outputs):
        assert child.returncode == 0, stderr
    keys = [stdout.strip() for stdout, _ in outputs]

    assert all(len(key) == 64 for key in keys), keys
    assert keys[0] == keys[1], "two cold processes signed with different keys"
    assert secret_file.read_text().strip() == keys[0]
    assert secret_file.stat().st_mode & 0o777 == 0o600
    # mkstemp names the staging file `<secret>.<random>`, so any leftover shows
    # up as a second entry; a complete run leaves only the key.
    assert [path.name for path in secrets_dir.iterdir()] == [secret_file.name]


# ---------------------------------------------------------------------------
# the route
# ---------------------------------------------------------------------------
def test_request_without_a_token_is_unauthorised(client):
    res = _call(client)
    assert res.status_code == 401
    assert "Unauthorized" in res.get_json()["message"]


def test_token_for_another_pair_is_unauthorised(client):
    res = _call(client, headers={
        "X-Investigation-Token": mint_pair_token(DRUG, "PRURITUS")})
    assert res.status_code == 401


def test_valid_token_reaches_the_workflow(client):
    res = _call(client, headers={
        "X-Investigation-Token": mint_pair_token(DRUG, EVENT)})
    assert res.status_code == 200
    assert res.get_json()["status"] == "VERIFIED"


def test_token_may_travel_in_the_query_string(client):
    token = mint_pair_token(DRUG, EVENT)
    with patch("app.repositories.pool.get_pooled_connection"), \
         patch("app.agents.investigation.InvestigationWorkflow.run",
               return_value=FAKE_REPORT):
        res = client.get(
            f"/api/investigate?drug={DRUG}&event={EVENT}&token={token}")
    assert res.status_code == 200


def test_admin_key_bypasses_the_page_token(client, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "operator-secret")
    _clear_settings_cache()
    res = _call(client, headers={"X-Admin-Key": "operator-secret"})
    assert res.status_code == 200


def test_wrong_admin_key_does_not_bypass(client, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "operator-secret")
    _clear_settings_cache()
    res = _call(client, headers={"X-Admin-Key": "guess"})
    assert res.status_code == 401


def test_rate_limit_returns_429_and_retry_after(client):
    protection._limiter = RateLimiter(per_minute=1, burst=1)
    token = {"X-Investigation-Token": mint_pair_token(DRUG, EVENT)}
    assert _call(client, headers=token).status_code == 200
    res = _call(client, headers=token)
    assert res.status_code == 429
    assert int(res.headers["Retry-After"]) >= 1
    assert "Too many investigations" in res.get_json()["message"]


def test_saturated_service_returns_503_instead_of_queueing(client, monkeypatch):
    guard = ConcurrencyGuard(limit=1)
    monkeypatch.setattr(protection, "_guard", guard)
    assert guard.try_acquire()          # someone else holds the only slot
    try:
        res = _call(client, headers={
            "X-Investigation-Token": mint_pair_token(DRUG, EVENT)})
    finally:
        guard.release()
    assert res.status_code == 503
    assert res.headers["Retry-After"] == "5"


def test_a_stored_dossier_costs_neither_a_token_nor_a_slot(client, monkeypatch):
    """A precomputed dossier is answered before both limits.

    The panel runs on every page view; the answer was computed at ingest, so
    the request must not spend a rate-limit token (burst is 1 here) or an
    in-flight slot (the only one is already taken).
    """
    guard = ConcurrencyGuard(limit=1)
    monkeypatch.setattr(protection, "_guard", guard)
    protection._limiter = RateLimiter(per_minute=1, burst=1)
    assert guard.try_acquire()          # someone else holds the only slot
    stored = Dossier(report=FAKE_REPORT, corpus_revision="rev-1",
                     source="stored")
    token = {"X-Investigation-Token": mint_pair_token(DRUG, EVENT)}
    try:
        with patch("app.services.investigation_service.InvestigationService.stored",
                   return_value=stored):
            first = client.get(
                f"/api/investigate?drug={DRUG}&event={EVENT}", headers=token)
            second = client.get(
                f"/api/investigate?drug={DRUG}&event={EVENT}", headers=token)
    finally:
        guard.release()
    assert first.status_code == 200
    assert second.status_code == 200          # would be 429 or 503 otherwise
    assert first.get_json()["dossier"]["source"] == "stored"
    assert second.get_json()["status"] == "VERIFIED"


def test_the_slot_is_released_even_when_the_workflow_fails(client, monkeypatch):
    guard = ConcurrencyGuard(limit=1)
    monkeypatch.setattr(protection, "_guard", guard)
    with patch("app.repositories.pool.get_pooled_connection",
               side_effect=RuntimeError("db down")):
        res = client.get(
            f"/api/investigate?drug={DRUG}&event={EVENT}",
            headers={"X-Investigation-Token": mint_pair_token(DRUG, EVENT)})
    assert res.status_code == 500
    assert guard.try_acquire()          # released, not leaked
    guard.release()


# ---------------------------------------------------------------------------
# the limiter itself
# ---------------------------------------------------------------------------
def test_bucket_refills_over_time():
    clock = [0.0]
    limiter = RateLimiter(per_minute=60, burst=2, clock=lambda: clock[0])
    assert limiter.consume("a") is None
    assert limiter.consume("a") is None
    assert limiter.consume("a") is not None      # burst spent
    clock[0] = 0.5                               # half a minute -> half a token
    assert limiter.consume("a") is not None
    clock[0] = 1.1                               # a full token has refilled
    assert limiter.consume("a") is None
    assert limiter.consume("b") is None          # other clients unaffected


def test_tracked_clients_stay_bounded():
    from app.api import protection as mod

    clock = [0.0]
    limiter = RateLimiter(per_minute=60, burst=1, clock=lambda: clock[0])
    for i in range(mod._MAX_TRACKED_CLIENTS + 5):
        limiter.consume(f"client-{i}")
    assert len(limiter._clients) <= mod._MAX_TRACKED_CLIENTS
