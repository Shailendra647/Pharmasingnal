"""Provenance tracking for FAERS data."""

import hashlib
import logging
from datetime import datetime

logger = logging.getLogger(__name__)


def compute_file_hash(filepath: str) -> str:
    """Compute SHA-256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def build_provenance_record(quarter: str, source_file: str) -> dict:
    """Build a provenance record for a data load."""
    return {
        "quarter": quarter,
        "source_file": source_file,
        "file_hash": compute_file_hash(source_file) if source_file else None,
        "loaded_at": datetime.utcnow().isoformat(),
    }
