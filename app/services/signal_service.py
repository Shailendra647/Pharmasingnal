"""Signal service for business logic."""

import logging

logger = logging.getLogger(__name__)


class SignalService:
    """Service layer for signal operations."""

    def __init__(self, signal_repo, settings):
        self.signal_repo = signal_repo
        self.settings = settings

    def get_signals(self, limit: int = 50, offset: int = 0, drug: str = None) -> dict:
        """Get paginated signals."""
        signals = self.signal_repo.get_all_signals(limit=limit)
        return {"signals": signals, "total": len(signals), "limit": limit, "offset": offset}

    def get_drug_profile(self, drug_name: str) -> dict:
        """Get drug profile with signals."""
        drug = self.signal_repo.get_drug_by_name(drug_name)
        signals = []
        if drug:
            signals = self.signal_repo.get_signals_for_drug(drug["id"])
        return {"drug": drug, "signals": signals}
