"""Document repository for RAG citations."""

import logging

logger = logging.getLogger(__name__)


class DocRepository:
    """Data access for document store."""

    def __init__(self, pool):
        self.pool = pool

    def search_docs(self, query: str, limit: int = 10) -> list:
        """Search documents by text."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, title, content, source FROM documents WHERE content ILIKE %s LIMIT %s",
                    (f"%{query}%", limit),
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]
