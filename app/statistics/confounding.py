"""Confounding analysis."""

import logging

logger = logging.getLogger(__name__)


def analyze_confounding(signals: list) -> dict:
    """Analyze confounding factors in signals."""
    return {"confounders": [], "adjusted": False}
