"""Citation service for evidence-linked references."""

import logging

logger = logging.getLogger(__name__)


class CitationService:
    """Generates citations for investigation dossiers."""

    def __init__(self, signal_repo):
        self.signal_repo = signal_repo

    def generate_citations(self, drug_name, signals, top_reactions) -> list:
        """Generate evidence citations."""
        citations = []
        for s in (signals or []):
            citations.append({
                "type": "signal",
                "drug": drug_name,
                "reaction": s.get("reaction", ""),
                "prr": s.get("prr", 0),
                "source": "FAERS",
            })
        return citations
