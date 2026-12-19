"""System service."""

import logging

logger = logging.getLogger(__name__)


class SystemService:
    """Service for system-level operations."""

    def __init__(self, system_repo, settings):
        self.system_repo = system_repo
        self.settings = settings

    def health(self) -> dict:
        """Get health status."""
        ok = self.system_repo.health_check()
        stats = {}
        try:
            stats = self.system_repo.get_stats()
        except Exception:
            pass
        return {"healthy": ok, "stats": stats}
