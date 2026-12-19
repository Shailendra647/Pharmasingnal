"""Repository for change detection data."""

import logging

logger = logging.getLogger(__name__)


class ChangesRepository:
    """Data access for signal change detection."""

    def __init__(self, pool):
        self.pool = pool

    def get_changes(self, limit: int = 50, offset: int = 0) -> list:
        """Get recent signal changes."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM signal_changes ORDER BY detected_at DESC LIMIT %s OFFSET %s",
                    (limit, offset),
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def count_changes(self) -> int:
        """Count total changes."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM signal_changes")
                return cur.fetchone()[0]
