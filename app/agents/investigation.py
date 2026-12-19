import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

from app.config.settings import Settings
from app.repositories.signal_repository import SignalRepository
from app.services.citation import CitationService
from app.services.dossier_view import DossierViewService
from app.services.verdict_service import VerdictService

logger = logging.getLogger(__name__)


@dataclass
class InvestigationContext:
    """Context gathered for an investigation."""

    drug_name: str
    drug_id: Optional[int] = None
    signals: List[Dict[str, Any]] = field(default_factory=list)
    case_count: int = 0
    reaction_count: int = 0
    top_reactions: List[Dict[str, Any]] = field(default_factory=list)
    labels: List[Dict[str, Any]] = field(default_factory=list)
    citations: List[Dict[str, Any]] = field(default_factory=list)
    verdict: Optional[Dict[str, Any]] = None
    dossier: Optional[Dict[str, Any]] = None
    errors: List[str] = field(default_factory=list)


class InvestigationAgent:
    """Orchestrates multi-step drug safety investigation."""

    def __init__(
        self,
        signal_repo: SignalRepository,
        citation_service: CitationService,
        dossier_service: DossierViewService,
        verdict_service: VerdictService,
        settings: Settings,
    ):
        self.signal_repo = signal_repo
        self.citation_service = citation_service
        self.dossier_service = dossier_service
        self.verdict_service = verdict_service
        self.settings = settings

    def investigate(self, drug_name: str) -> InvestigationContext:
        """Run full investigation for a drug."""
        ctx = InvestigationContext(drug_name=drug_name)

        # Step 1: Resolve drug
        try:
            drug = self.signal_repo.get_drug_by_name(drug_name)
            if drug:
                ctx.drug_id = drug["id"]
                ctx.case_count = drug.get("case_count", 0)
        except Exception as e:
            ctx.errors.append(f"Drug resolution failed: {e}")
            logger.exception("Drug resolution failed for %s", drug_name)

        # Step 2: Get signals
        try:
            if ctx.drug_id:
                ctx.signals = self.signal_repo.get_signals_for_drug(ctx.drug_id)
        except Exception as e:
            ctx.errors.append(f"Signal retrieval failed: {e}")
            logger.exception("Signal retrieval failed for %s", drug_name)

        # Step 3: Get top reactions
        try:
            if ctx.drug_id:
                ctx.top_reactions = self.signal_repo.get_top_reactions_for_drug(ctx.drug_id)
        except Exception as e:
            ctx.errors.append(f"Reaction retrieval failed: {e}")
            logger.exception("Reaction retrieval failed for %s", drug_name)

        # Step 4: Get labels
        try:
            if ctx.drug_id:
                ctx.labels = self.signal_repo.get_labels_for_drug(ctx.drug_id)
        except Exception as e:
            ctx.errors.append(f"Label retrieval failed: {e}")
            logger.exception("Label retrieval failed for %s", drug_name)

        # Step 5: Generate citations
        try:
            ctx.citations = self.citation_service.generate_citations(
                drug_name=drug_name,
                signals=ctx.signals,
                top_reactions=ctx.top_reactions,
            )
        except Exception as e:
            ctx.errors.append(f"Citation generation failed: {e}")
            logger.exception("Citation generation failed for %s", drug_name)

        # Step 6: Compute verdict
        try:
            ctx.verdict = self.verdict_service.compute_verdict(
                signals=ctx.signals,
                case_count=ctx.case_count,
                top_reactions=ctx.top_reactions,
            )
        except Exception as e:
            ctx.errors.append(f"Verdict computation failed: {e}")
            logger.exception("Verdict computation failed for %s", drug_name)

        # Step 7: Build dossier view
        try:
            ctx.dossier = self.dossier_service.build_dossier(ctx)
        except Exception as e:
            ctx.errors.append(f"Dossier build failed: {e}")
            logger.exception("Dossier build failed for %s", drug_name)

        return ctx

    def to_dict(self, ctx: InvestigationContext) -> Dict[str, Any]:
        """Convert context to serializable dict."""
        return {
            "drug_name": ctx.drug_name,
            "drug_id": ctx.drug_id,
            "case_count": ctx.case_count,
            "signal_count": len(ctx.signals),
            "signals": ctx.signals,
            "top_reactions": ctx.top_reactions,
            "labels": ctx.labels,
            "citations": ctx.citations,
            "verdict": ctx.verdict,
            "dossier": ctx.dossier,
            "errors": ctx.errors,
        }
