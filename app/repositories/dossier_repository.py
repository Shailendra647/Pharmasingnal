"""Repository for investigation dossiers."""

import json
import logging

logger = logging.getLogger(__name__)


class DossierRepository:
    """Data access for dossier storage."""

    def __init__(self, pool):
        self.pool = pool

    def get_dossier(self, drug_name: str) -> dict:
        """Get a dossier by drug name."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM dossiers WHERE drug_name = %s", (drug_name,)
                )
                row = cur.fetchone()
                if not row:
                    return {}
                cols = [d[0] for d in cur.description]
                result = dict(zip(cols, row))
                if result.get("content") and isinstance(result["content"], str):
                    try:
                        result["content"] = json.loads(result["content"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                return result

    def save_dossier(self, drug_name: str, content: dict) -> None:
        """Save a dossier."""
        with self.pool.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO dossiers (drug_name, content, created_at) VALUES (%s, %s, NOW()) "
                    "ON CONFLICT (drug_name) DO UPDATE SET content = EXCLUDED.content, created_at = NOW()",
                    (drug_name, json.dumps(content)),
                )
                conn.commit()
