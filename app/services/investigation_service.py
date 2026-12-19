"""Investigation service."""

import logging

logger = logging.getLogger(__name__)


class InvestigationService:
    """Service for drug investigations."""

    def __init__(self, signal_repo, citation_service):
        self.signal_repo = signal_repo
        self.citation_service = citation_service

    def investigate(self, drug_name: str) -> dict:
        """Run investigation for a drug."""
        drug = self.signal_repo.get_drug_by_name(drug_name)
        signals = []
        if drug:
            signals = self.signal_repo.get_signals_for_drug(drug["id"])
        citations = self.citation_service.generate_citations(drug_name, signals, [])
        return {
            "drug_name": drug_name,
            "drug": drug,
            "signals": signals,
            "citations": citations,
        }
