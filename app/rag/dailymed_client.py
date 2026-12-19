"""DailyMed API client for drug label retrieval."""

import logging

import requests

logger = logging.getLogger(__name__)

DAILYMED_BASE = "https://dailymed.nlm.nih.gov/dailymed/services/v2"


class DailyMedClient:
    """Client for DailyMed SPL label API."""

    def __init__(self, api_key: str = ""):
        self.api_key = api_key
        self.session = requests.Session()

    def search_drug(self, drug_name: str) -> list:
        """Search for a drug in DailyMed."""
        try:
            resp = self.session.get(
                f"{DAILYMED_BASE}/spls.json",
                params={"drug_name": drug_name, "pagesize": 5},
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("data", [])
        except Exception as e:
            logger.warning("DailyMed search failed for %s: %s", drug_name, e)
            return []

    def get_label(self, set_id: str) -> dict:
        """Get full label (SPL) for a set ID."""
        try:
            resp = self.session.get(
                f"{DAILYMED_BASE}/spls/{set_id}.json",
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.warning("DailyMed label fetch failed for %s: %s", set_id, e)
            return {}
