"""Connection pool for PostgreSQL."""

import logging
import threading

import psycopg2
from psycopg2 import pool as pg_pool

logger = logging.getLogger(__name__)


class ConnectionPool:
    """Thread-safe connection pool wrapper."""

    def __init__(self, dsn: str, min_conn: int = 2, max_conn: int = 10):
        self.dsn = dsn
        self._pool = pg_pool.ThreadedConnectionPool(min_conn, max_conn, dsn)
        self._lock = threading.Lock()

    def get_connection(self):
        """Get a connection from the pool (context manager)."""
        return _PooledConnection(self._pool, self._lock)

    def close(self):
        """Close all connections."""
        self._pool.closeall()


class _PooledConnection:
    """Context manager for pooled connections."""

    def __init__(self, pool, lock):
        self.pool = pool
        self.lock = lock
        self.conn = None

    def __enter__(self):
        with self.lock:
            self.conn = self.pool.getconn()
        return self.conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            if exc_type:
                self.conn.rollback()
            else:
                self.conn.commit()
            with self.lock:
                self.pool.putconn(self.conn)
        return False
