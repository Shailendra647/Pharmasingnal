"""Unit tests for SignalService profile caching and edge cases (Phase 2)."""
from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from app.services.signal_service import (
    ProfileCache,
    SignalService,
    clear_profile_caches,
)


@pytest.fixture(autouse=True)
def clean_cache():
    clear_profile_caches()
    yield
    clear_profile_caches()


def test_drug_profile_caching():
    svc = SignalService(database_url="postgresql://test:test@localhost:5432/testdb")
    fake_profile = {
        "drug": "WARFARIN",
        "total_cases": 120,
        "roles": [{"role": "PS", "cases": 100}],
        "sex_distribution": [{"sex": "M", "cases": 60}],
        "age_distribution": [{"age_group": "65+ Senior", "cases": 80}],
        "top_signals": [],
        "quarterly_trend": [],
    }

    with patch("app.repositories.signal_repository.connect") as mock_connect, \
         patch("app.repositories.signal_repository.get_drug_profile", return_value=fake_profile) as mock_repo_call:
        mock_conn = MagicMock()
        mock_connect.return_value = mock_conn

        # Call 1: Miss -> fetches from repo
        payload1, status1 = svc.get_drug_profile("WARFARIN")
        assert status1 == 200
        assert payload1["drug"] == "WARFARIN"
        assert mock_repo_call.call_count == 1
        assert mock_conn.close.call_count == 1

        # Call 2: Hit -> served from memory cache without hitting DB
        payload2, status2 = svc.get_drug_profile("WARFARIN")
        assert status2 == 200
        assert payload2["drug"] == "WARFARIN"
        assert mock_repo_call.call_count == 1  # Not called again
        assert mock_conn.close.call_count == 1


def test_event_profile_caching():
    svc = SignalService(database_url="postgresql://test:test@localhost:5432/testdb")
    fake_profile = {
        "event": "HYPOTENSION",
        "total_cases": 50,
        "sex_distribution": [{"sex": "F", "cases": 30}],
        "age_distribution": [{"age_group": "45-64 Middle", "cases": 30}],
        "top_drugs": [],
        "quarterly_trend": [],
    }

    with patch("app.repositories.signal_repository.connect") as mock_connect, \
         patch("app.repositories.signal_repository.get_event_profile", return_value=fake_profile) as mock_repo_call:
        mock_conn = MagicMock()
        mock_connect.return_value = mock_conn

        payload1, status1 = svc.get_event_profile("HYPOTENSION")
        assert status1 == 200
        assert mock_repo_call.call_count == 1

        payload2, status2 = svc.get_event_profile("HYPOTENSION")
        assert status2 == 200
        assert mock_repo_call.call_count == 1


def test_cache_expiration():
    svc = SignalService(database_url="postgresql://test:test@localhost:5432/testdb")
    fake_profile = {
        "drug": "ASPIRIN",
        "total_cases": 200,
        "roles": [],
        "sex_distribution": [],
        "age_distribution": [],
        "top_signals": [],
        "quarterly_trend": [],
    }

    with patch("app.repositories.signal_repository.connect") as mock_connect, \
         patch("app.repositories.signal_repository.get_drug_profile", return_value=fake_profile) as mock_repo_call:
        mock_conn = MagicMock()
        mock_connect.return_value = mock_conn

        # Seed cache
        svc.get_drug_profile("ASPIRIN")
        assert mock_repo_call.call_count == 1

        # Advance time beyond TTL (300 seconds)
        with patch("time.time", return_value=time.time() + 400):
            svc.get_drug_profile("ASPIRIN")
            assert mock_repo_call.call_count == 2


def test_clear_profile_caches():
    svc = SignalService(database_url="postgresql://test:test@localhost:5432/testdb")
    fake_profile = {"drug": "METFORMIN", "total_cases": 10}

    with patch("app.repositories.signal_repository.connect") as mock_connect, \
         patch("app.repositories.signal_repository.get_drug_profile", return_value=fake_profile) as mock_repo_call:
        mock_conn = MagicMock()
        mock_connect.return_value = mock_conn

        svc.get_drug_profile("METFORMIN")
        assert mock_repo_call.call_count == 1

        clear_profile_caches()

        svc.get_drug_profile("METFORMIN")
        assert mock_repo_call.call_count == 2


def test_lru_cache_eviction_does_not_wipe_entire_cache():
    """Verify that reaching capacity evicts only the least-recently-used item."""
    cache = ProfileCache(max_entries=3, ttl_seconds=300)
    k1 = ("db", "DRUG1")
    k2 = ("db", "DRUG2")
    k3 = ("db", "DRUG3")
    k4 = ("db", "DRUG4")

    cache.set(k1, {"drug": "1"}, 200)
    cache.set(k2, {"drug": "2"}, 200)
    cache.set(k3, {"drug": "3"}, 200)

    # Access k1 to make it most recently used (order now: k2, k3, k1)
    res = cache.get(k1)
    assert res is not None

    # Adding k4 must evict k2 (the oldest untouched entry), NOT wipe everything
    cache.set(k4, {"drug": "4"}, 200)
    assert len(cache) == 3
    assert k2 not in cache
    assert k1 in cache
    assert k3 in cache
    assert k4 in cache


def test_lru_cache_prunes_expired_entries_first():
    """Verify that expired items are pruned before evicting unexpired LRU items."""
    cache = ProfileCache(max_entries=3, ttl_seconds=100)
    k1 = ("db", "EXPIRED1")
    k2 = ("db", "ACTIVE2")
    k3 = ("db", "ACTIVE3")
    k4 = ("db", "NEW4")

    t0 = 1000.0
    with patch("time.time", return_value=t0):
        cache.set(k1, {"v": 1}, 200)

    # Insert k2 and k3 later
    with patch("time.time", return_value=t0 + 50):
        cache.set(k2, {"v": 2}, 200)
        cache.set(k3, {"v": 3}, 200)

    # Insert k4 at t0 + 120 (k1 is now expired because 120 > 100)
    with patch("time.time", return_value=t0 + 120):
        cache.set(k4, {"v": 4}, 200)
        assert len(cache) == 3
        assert k1 not in cache
        assert k2 in cache
        assert k3 in cache
        assert k4 in cache
