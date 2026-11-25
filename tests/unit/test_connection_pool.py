"""Unit tests for database connection pooling (Phase 2)."""
from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import psycopg2
import pytest
from psycopg2.pool import PoolError

from app.repositories.pool import (
    PooledConnectionWrapper,
    close_all_pools,
    connection_context,
    get_pool,
    get_pooled_connection,
    statement_timeout_option,
)


@pytest.fixture(autouse=True)
def cleanup_pools():
    close_all_pools()
    yield
    close_all_pools()


def test_pooled_connection_wrapper_returns_to_pool_on_close():
    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_conn.closed = False

    wrapper = PooledConnectionWrapper(mock_pool, mock_conn)
    # Cursor call delegates to underlying connection
    cur = wrapper.cursor()
    assert cur == mock_conn.cursor.return_value

    # Close returns connection to pool
    wrapper.close()
    mock_conn.rollback.assert_called_once()
    mock_pool.putconn.assert_called_once_with(mock_conn)

    # Calling close again is idempotent
    wrapper.close()
    assert mock_pool.putconn.call_count == 1


def test_pooled_connection_wrapper_context_manager():
    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_conn.closed = False

    with PooledConnectionWrapper(mock_pool, mock_conn) as conn:
        assert conn._conn == mock_conn

    mock_pool.putconn.assert_called_once_with(mock_conn)


def test_connection_context_manager():
    mock_wrapper = MagicMock()
    with patch("app.repositories.pool.get_pooled_connection", return_value=mock_wrapper) as mock_get:
        with connection_context("postgresql://localhost:5432/testdb") as conn:
            assert conn == mock_wrapper
        mock_get.assert_called_once_with("postgresql://localhost:5432/testdb", connect_timeout=10)
        mock_wrapper.close.assert_called_once()


def test_an_unreachable_database_falls_back_directly_and_logs(caplog):
    """OperationalError while acquiring is an acquisition failure: degrade, loudly."""
    with patch("app.repositories.pool.get_pool",
               side_effect=psycopg2.OperationalError("could not connect to server")), \
         patch("psycopg2.connect") as mock_direct_connect:
        mock_direct_conn = MagicMock()
        mock_direct_connect.return_value = mock_direct_conn

        with caplog.at_level(logging.WARNING, logger="app.repositories.pool"):
            conn = get_pooled_connection(
                "postgresql://user:s3cret@dbhost:5432/testdb", connect_timeout=5
            )

    assert conn == mock_direct_conn
    mock_direct_connect.assert_called_once_with(
        "postgresql://user:s3cret@dbhost:5432/testdb",
        connect_timeout=5,
        options=statement_timeout_option(),
    )
    assert "direct connection" in caplog.text
    assert "dbhost:5432/testdb" in caplog.text
    assert "s3cret" not in caplog.text, "the DSN carries a password; logs must not"


def test_an_exhausted_pool_falls_back_directly_and_logs(caplog):
    pool = MagicMock()
    pool.getconn.side_effect = PoolError("connection pool exhausted")
    with patch("app.repositories.pool.get_pool", return_value=pool), \
         patch("psycopg2.connect") as mock_direct_connect:
        mock_direct_conn = MagicMock()
        mock_direct_connect.return_value = mock_direct_conn

        with caplog.at_level(logging.WARNING, logger="app.repositories.pool"):
            conn = get_pooled_connection("postgresql://localhost:5432/testdb")

    assert conn == mock_direct_conn
    assert "PoolError" in caplog.text


def test_a_non_acquisition_error_from_the_pool_is_not_hidden():
    """A defect in the pool must surface, not become a second connection."""
    with patch("app.repositories.pool.get_pool", side_effect=RuntimeError("pool bug")), \
         patch("psycopg2.connect") as mock_direct_connect:
        with pytest.raises(RuntimeError, match="pool bug"):
            get_pooled_connection("postgresql://localhost:5432/testdb")

    mock_direct_connect.assert_not_called()


def test_a_failure_after_a_successful_checkout_is_not_swallowed():
    """The wrapper is built outside the fallback: its failure is a bug to report."""
    pool = MagicMock()
    with patch("app.repositories.pool.get_pool", return_value=pool), \
         patch("app.repositories.pool.PooledConnectionWrapper",
               side_effect=RuntimeError("wrapper bug")), \
         patch("psycopg2.connect") as mock_direct_connect:
        with pytest.raises(RuntimeError, match="wrapper bug"):
            get_pooled_connection("postgresql://localhost:5432/testdb")

    mock_direct_connect.assert_not_called()

