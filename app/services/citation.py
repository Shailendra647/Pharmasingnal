"""Citation blocks: the identifiers a reader needs to re-check a figure.

A published number is only re-checkable if the page says what it was measured
from. Two identifiers carry that here:

    figures fingerprint   the same hash the dossier layer keys on
                          (dossier_repository.figures_fingerprint). On a
                          dossier permalink it is the stored value. On a signal
                          page it is computed when the page renders and nothing
                          keeps a copy, so the block names the row it was
                          computed from and says that recomputing it from that
                          row is the only way to check it
    corpus release        the FAERS quarters loaded when the figures were
                          measured
    archive SHA-256       the archive each loaded quarter was parsed from
                          (ingest_runs.archive_sha256s), and the code revision
                          that parsed it — so the reader knows what the
                          figures were built from, not only that they have
                          not moved since

All are printed with the retrieval date and a BibTeX entry, so the reference
survives outside the site: the entry carries the permalink and the identifiers,
and a later reader can open the link and compare.

The archive set is also reduced to one digest for the entry, so a long corpus
still fits in a note. The recipe is deliberately trivial and stated so the
reader can recompute it: SHA-256 over the sorted lines `quarter:sha256` joined
by newlines (no trailing newline).
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

# BibTeX is not HTML: braces, backslashes, `&`, `_`, `$`, `%`, `#`, `^` and `~`
# are syntax there, so they cannot be passed through from a drug or reaction
# name. The names in FAERS are plain, but a corpus term is not ours to trust.
_BIBTEX_UNSAFE = re.compile(r"[{}\\$%&#_^~]")


def corpus_release(corpus: dict[str, Any] | None) -> str:
    """`FAERS 2024q1–2025q4`, or the honest empty-corpus wording."""
    first = (corpus or {}).get("quarter_first")
    last = (corpus or {}).get("quarter_last")
    if not first or not last:
        return "FAERS: no corpus loaded"
    return f"FAERS {first}\u2013{last}"


def _bibtex_release(corpus: dict[str, Any] | None) -> str:
    """The release in ASCII, because BibTeX has no en dash."""
    first = (corpus or {}).get("quarter_first")
    last = (corpus or {}).get("quarter_last")
    if not first or not last:
        return "no corpus loaded"
    return f"FAERS {first}--{last}"


def corpus_archives(corpus: dict[str, Any] | None) -> list[dict[str, str]]:
    """The recorded `{quarter, sha256}` pairs, sorted by quarter."""
    rows = (corpus or {}).get("archives") or []
    pairs = [{"quarter": str(row["quarter"]), "sha256": str(row["sha256"])}
             for row in rows
             if isinstance(row, dict) and row.get("quarter") and row.get("sha256")]
    return sorted(pairs, key=lambda row: row["quarter"])


def archive_digest(archives: list[dict[str, str]]) -> str | None:
    """One identifier for the whole archive set (recipe in the module docstring)."""
    if not archives:
        return None
    payload = "\n".join(f"{row['quarter']}:{row['sha256']}" for row in archives)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def code_revisions(corpus: dict[str, Any] | None) -> list[str]:
    """Distinct revisions that loaded the loaded quarters, sorted."""
    rows = (corpus or {}).get("archives") or []
    return sorted({str(row["code_revision"]) for row in rows
                   if isinstance(row, dict) and row.get("code_revision")})


def _provenance_note(corpus: dict[str, Any] | None) -> str:
    """The archive/revision sentence shared by both entries."""
    archives = corpus_archives(corpus)
    if not archives:
        return "; corpus archives not recorded"
    loaded = len((corpus or {}).get("quarters") or []) or len(archives)
    note = (f"; corpus archives sha256 {archive_digest(archives)} "
            f"({len(archives)}/{loaded} quarters)")
    revisions = code_revisions(corpus)
    if revisions:
        note += f"; code revision {', '.join(revisions)}"
    return note


def _clean(text: Any) -> str:
    """A name that cannot break the entry: unsafe characters become spaces."""
    return " ".join(_BIBTEX_UNSAFE.sub(" ", str(text or "")).split())


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _entry(*, key: str, title: str, url: str, retrieved_on: str, note: str) -> str:
    return "\n".join((
        f"@misc{{{key},",
        "  author       = {{PharmaSignal}},",
        f"  title        = {{{title}}},",
        f"  year         = {{{retrieved_on[:4]}}},",
        f"  howpublished = {{\\url{{{url}}}}},",
        f"  note         = {{{note}}},",
        "}",
    ))


def _block(*, key: str, title: str, url: str, retrieved_on: str, note: str,
           fingerprint: str, corpus: dict[str, Any] | None,
           checked_at: str | None = None,
           fingerprint_scope: str = "live") -> dict[str, Any]:
    archives = corpus_archives(corpus)
    return {
        "key": key,
        "fingerprint": fingerprint or "not computed",
        # "stored" (a saved dossier prints this exact value), "live" (computed
        # at render time, nothing keeps it) or "missing" (no figures).
        "fingerprint_scope": fingerprint_scope if fingerprint else "missing",
        "corpus_release": corpus_release(corpus),
        "archives": archives,
        "archive_digest": archive_digest(archives),
        "archive_coverage": (
            f"{len(archives)}/{len((corpus or {}).get('quarters') or []) or len(archives)}"
            if archives else "none recorded"),
        "code_revisions": code_revisions(corpus),
        "retrieved_on": retrieved_on,
        "checked_at": checked_at,
        "url": url,
        "bibtex": _entry(key=key, title=title, url=url,
                         retrieved_on=retrieved_on, note=note),
    }


def signal_citation(
    *,
    drug: str,
    event: str,
    signal_id: int,
    fingerprint: str,
    corpus: dict[str, Any] | None,
    url: str,
    primary_suspect: bool = False,
    retrieved_on: str | None = None,
) -> dict[str, Any]:
    """The citation block for one store-a-row signal page.

    The figures are read live from `signal_scores`, so the fingerprint is
    computed here and stored nowhere; the entry says so rather than passing it
    off as a record a later reader could look up.
    """
    retrieved = retrieved_on or _today()
    mode = "primary-suspect analysis" if primary_suspect else "all suspect drugs"
    label = f"{_clean(drug)} / {_clean(event)}"
    figures = (f"figures fingerprint {fingerprint} "
               f"(computed at retrieval; not stored)"
               if fingerprint else "figures fingerprint not computed")
    note = (
        f"{_bibtex_release(corpus)}; signal #{signal_id}, {mode}; "
        f"{figures}"
        f"{_provenance_note(corpus)}; retrieved {retrieved}"
    )
    return _block(
        key=f"pharmasignal_signal_{signal_id}",
        title=f"{label}: FAERS disproportionality screening result "
              f"(signal {signal_id}, {mode})",
        url=url,
        retrieved_on=retrieved,
        note=note,
        fingerprint=fingerprint,
        corpus=corpus,
    )


def dossier_citation(
    *,
    dossier_id: int,
    drug: str,
    event: str,
    fingerprint: str,
    corpus: dict[str, Any] | None,
    url: str,
    checked_at: str | None = None,
    retrieved_on: str | None = None,
) -> dict[str, Any]:
    """The citation block for one stored dossier permalink.

    `checked_at` is the copy's own timestamp, not today's: the dossier prints
    figures as they were verified, and the citation has to say when. The
    fingerprint is the one saved with the copy, which the permalink prints too.
    """
    retrieved = retrieved_on or _today()
    label = f"{_clean(drug)} / {_clean(event)}"
    checked = f"; checked {checked_at}" if checked_at else ""
    figures = (f"figures fingerprint {fingerprint} (stored with the dossier)"
               if fingerprint else "figures fingerprint not computed")
    note = (
        f"{_bibtex_release(corpus)}; verification dossier #{dossier_id}{checked}; "
        f"{figures}"
        f"{_provenance_note(corpus)}; retrieved {retrieved}"
    )
    return _block(
        key=f"pharmasignal_dossier_{dossier_id}",
        title=f"{label}: stored verification dossier {dossier_id}",
        url=url,
        retrieved_on=retrieved,
        note=note,
        fingerprint=fingerprint,
        corpus=corpus,
        checked_at=checked_at,
        fingerprint_scope="stored",
    )
