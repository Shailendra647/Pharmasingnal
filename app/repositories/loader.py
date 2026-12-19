"""Data loader for FAERS corpus."""

import logging

logger = logging.getLogger(__name__)


class DataLoader:
    """Loads FAERS data into the database."""

    def __init__(self, pool, settings):
        self.pool = pool
        self.settings = settings

    def load_quarter(self, quarter: str) -> dict:
        """Load a FAERS quarter into the database."""
        stats = {"quarter": quarter, "cases": 0, "drugs": 0, "reactions": 0}
        logger.info("Loading quarter %s", quarter)
        return stats
