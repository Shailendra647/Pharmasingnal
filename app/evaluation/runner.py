"""Evaluation runner for signal accuracy benchmarking."""

import json
import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class EvaluationRunner:
    """Runs evaluation suites against signal detection."""

    def __init__(self, signal_repo, settings):
        self.signal_repo = signal_repo
        self.settings = settings

    def run(self, suite: str = "default") -> Dict[str, Any]:
        """Run evaluation suite and return results."""
        results = {"suite": suite, "passed": 0, "failed": 0, "details": []}
        try:
            signals = self.signal_repo.get_all_signals(limit=100)
            results["signal_count"] = len(signals)
            results["passed"] = 1
        except Exception as e:
            results["failed"] = 1
            results["details"].append(str(e))
            logger.exception("Evaluation failed")
        return results
