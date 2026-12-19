"""Provenance repository."""

import logging

logger = logging.getLogger(__name__)


class ProvenanceRepository:
    """Data access for provenance records."""

    def __init__(self, pool):
        self.pool = pool

    def get_provenance(self, quarter: str = None) -> list:
        """Get provenance records."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                if quarter:
                    cur.execute(
                        "SELECT * FROM provenance WHERE quarter = %s", (quarter,)
                    )
                else:
                    cur.execute("SELECT * FROM provenance")
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]
