"""Case drilldown service."""

import logging

logger = logging.getLogger(__name__)


class CaseDrilldownService:
    """Service for case-level drilldown."""

    def __init__(self, signal_repo):
        self.signal_repo = signal_repo

    def get_case_details(self, case_id: int) -> dict:
        """Get details for a specific case."""
        return {"case_id": case_id, "details": ""}
