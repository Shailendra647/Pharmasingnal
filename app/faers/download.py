"""FAERS data download utilities."""

import logging
import os
import zipfile
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

FAERS_BASE_URL = "https://fis.fda.gov/content/Exports/"


def download_quarter(quarter: str, dest_dir: str) -> str:
    """Download a FAERS quarterly data file.

    Args:
        quarter: Quarter string like '2025Q4'.
        dest_dir: Destination directory.

    Returns:
        Path to downloaded file.
    """
    # Convert 2025Q4 -> faers_ascii_2025q4.zip
    q_lower = quarter.lower()
    filename = f"faers_ascii_{q_lower}.zip"
    url = f"{FAERS_BASE_URL}{filename}"
    dest = Path(dest_dir) / filename
    os.makedirs(dest_dir, exist_ok=True)

    if dest.exists():
        logger.info("File already exists: %s", dest)
        return str(dest)

    logger.info("Downloading %s", url)
    response = requests.get(url, stream=True, timeout=300)
    response.raise_for_status()

    with open(dest, "wb") as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)

    logger.info("Downloaded to %s", dest)
    return str(dest)


def extract_quarter(zip_path: str, dest_dir: str) -> str:
    """Extract a FAERS quarterly zip file."""
    extract_dir = Path(dest_dir) / Path(zip_path).stem
    os.makedirs(extract_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)
    logger.info("Extracted to %s", extract_dir)
    return str(extract_dir)
