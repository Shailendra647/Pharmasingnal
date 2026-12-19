import logging

logger = logging.getLogger(__name__)


class SignalRepository:
    """Data access for signals, drugs, reactions."""

    def __init__(self, pool):
        self.pool = pool

    def get_drug_by_name(self, drug_name: str):
        """Get drug by name (case-insensitive)."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, drug_name, case_count FROM drugs WHERE UPPER(drug_name) = UPPER(%s)",
                    (drug_name,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                cols = [d[0] for d in cur.description]
                return dict(zip(cols, row))

    def get_signals_for_drug(self, drug_id: int) -> list:
        """Get signals for a drug."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM signals WHERE drug_id = %s ORDER BY prr DESC", (drug_id,)
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def get_top_reactions_for_drug(self, drug_id: int, limit: int = 10) -> list:
        """Get top reactions for a drug."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT reaction, COUNT(*) as cnt FROM case_reactions cr "
                    "JOIN cases c ON cr.case_id = c.id WHERE c.drug_id = %s "
                    "GROUP BY reaction ORDER BY cnt DESC LIMIT %s",
                    (drug_id, limit),
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def get_labels_for_drug(self, drug_id: int) -> list:
        """Get labels for a drug."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM labels WHERE drug_id = %s", (drug_id,)
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def get_all_signals(self, limit: int = 100) -> list:
        """Get all signals."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM signals ORDER BY prr DESC LIMIT %s", (limit,)
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]
