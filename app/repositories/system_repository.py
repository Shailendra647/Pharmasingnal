"""System repository for health checks and metadata."""

import logging

logger = logging.getLogger(__name__)


class SystemRepository:
    """Data access for system-level queries."""

    def __init__(self, pool):
        self.pool = pool

    def health_check(self) -> bool:
        """Check database connectivity."""
        try:
            with self.pool.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    return cur.fetchone()[0] == 1
        except Exception:
            return False

    def get_stats(self) -> dict:
        """Get system statistics."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM cases")
                case_count = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM drugs")
                drug_count = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM signals")
                signal_count = cur.fetchone()[0]
                return {
                    "cases": case_count,
                    "drugs": drug_count,
                    "signals": signal_count,
                }
