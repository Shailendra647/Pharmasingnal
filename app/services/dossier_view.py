"""Dossier view service."""

import logging

logger = logging.getLogger(__name__)


class DossierViewService:
    """Builds investigation dossier views."""

    def __init__(self, dossier_repo, signal_repo):
        self.dossier_repo = dossier_repo
        self.signal_repo = signal_repo

    def build_dossier(self, ctx) -> dict:
        """Build dossier from investigation context."""
        return {
            "drug_name": getattr(ctx, "drug_name", ""),
            "case_count": getattr(ctx, "case_count", 0),
            "signal_count": len(getattr(ctx, "signals", []) or []),
            "verdict": getattr(ctx, "verdict", None),
            "citations": getattr(ctx, "citations", []),
        }
