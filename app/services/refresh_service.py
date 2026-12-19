"""Refresh service for quarterly data."""

import logging

logger = logging.getLogger(__name__)


class RefreshService:
    """Service for refreshing quarterly data."""

    def __init__(self, signal_repo, settings):
        self.signal_repo = signal_repo
        self.settings = settings

    def refresh(self, quarter: str) -> dict:
        """Refresh data for a quarter."""
        return {"quarter": quarter, "status": "ok"}
