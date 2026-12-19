"""Verdict service for signal assessment."""

import logging

logger = logging.getLogger(__name__)


class VerdictService:
    """Computes safety verdicts from signals."""

    def compute_verdict(self, signals, case_count, top_reactions) -> dict:
        """Compute a safety verdict."""
        signal_count = len(signals or [])
        if signal_count == 0:
            return {"verdict": "no_signals", "confidence": "low", "summary": "No signals detected."}
        if signal_count >= 5:
            return {"verdict": "signals_detected", "confidence": "high", "summary": f"{signal_count} signals detected."}
        return {"verdict": "signals_detected", "confidence": "medium", "summary": f"{signal_count} signals detected."}
