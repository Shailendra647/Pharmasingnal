"""Archive hashing and code-revision capture (migrations/010).

These are the two inputs a published figure has to name; both are captured once
at ingest, so the only thing to pin is that they come from the real bytes and
the real code, and that an unknown input stays unknown.
"""
from __future__ import annotations

import hashlib

from app.faers.provenance import archive_hashes, code_revision, sha256_file


def test_the_hash_is_of_the_file_bytes(tmp_path):
    archive = tmp_path / "ASCII-2024q1.zip"
    archive.write_bytes(b"faers archive")
    assert sha256_file(archive) == hashlib.sha256(b"faers archive").hexdigest()


def test_only_archives_that_exist_are_recorded(tmp_path):
    (tmp_path / "archives").mkdir()
    (tmp_path / "archives" / "ASCII-2024q1.zip").write_bytes(b"q1")

    hashes = archive_hashes(["2024q1", "2024q2"], tmp_path)

    assert hashes == {"2024q1": hashlib.sha256(b"q1").hexdigest()}


def test_the_deployment_revision_wins_over_git(monkeypatch):
    monkeypatch.setenv("CODE_REVISION", "deploy-abc123")
    assert code_revision() == "deploy-abc123"
