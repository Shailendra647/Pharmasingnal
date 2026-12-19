"""What an ingest run was built from: archive hashes and the code revision.

Two identifiers make a published figure traceable to its inputs:

    archive SHA-256   the FAERS ASCII archive a quarter's quarter's rows were parsed from
    code revision     the commit the parser/loader ran at

Neither can be recovered after the fact, so both are captured at ingest time
and stored on the run (migrations/010, `ingest_runs.archive_sha256s` /
`code_revision`). When an input is unknown the callers record nothing and the
pages print "not recorded" — an absent hash is a fact too.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Iterable

CHUNK = 1024 * 1024

# Deployment platforms inject the commit under their own name; all of them are
# cheaper and more reliable than asking git, which may not exist in the image.
_REVISION_ENV = ("CODE_REVISION", "RAILWAY_GIT_COMMIT_SHA", "GIT_COMMIT",
                 "SOURCE_VERSION")
_REPO_ROOT = Path(__file__).resolve().parents[2]


def sha256_file(path: Path) -> str:
    """SHA-256 of a file, read in fixed-size blocks (FAERS archives are large)."""
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def archive_path(raw_root: Path | str, quarter: str) -> Path:
    """Where the downloader keeps a quarter's archive (app/faers/download.py)."""
    return Path(raw_root) / "archives" / f"ASCII-{quarter}.zip"


def archive_hashes(quarters: Iterable[str],
                   raw_root: Path | str) -> dict[str, str]:
    """`{quarter: sha256}` for the archives present under `raw_root`.

    Quarters without a stored archive are omitted rather than hashed from the
    extracted text: the archive is the published artifact, and a hash of a
    local extract would not let anyone else check it.
    """
    hashes: dict[str, str] = {}
    for quarter in quarters:
        path = archive_path(raw_root, quarter)
        if path.is_file():
            hashes[quarter] = sha256_file(path)
    return hashes


def code_revision(root: Path | str | None = None) -> str | None:
    """The running code's revision, or None when it cannot be determined.

    Environment first (deployments usually have no `.git`), then git. A
    modified working tree is marked `-dirty`: the commit alone would claim a
    tree that is not what ran.
    """
    for name in _REVISION_ENV:
        value = os.environ.get(name, "").strip()
        if value:
            return value[:80]
    repo = str(root or _REPO_ROOT)
    try:
        head = subprocess.run(
            ["git", "-C", repo, "git", "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        if head.returncode != 0 or not head.stdout.strip():
            return None
        revision = head.stdout.strip()[:80]
        status = subprocess.run(
            ["git", "-C", repo, "status", "--porcelain", "--untracked-files=no"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return revision + ("-dirty" if status.returncode == 0 and status.stdout.strip()
                       else "")
