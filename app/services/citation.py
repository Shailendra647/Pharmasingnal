"""Citation blocks: the identifiers a reader needs to re-check a figure.

A published number is only re-checkable if the page says what it was measured
from. Two identifiers carry that here:

    figures fingerprint   the same hash the dossier layer keys on
                          (dossier_repository.figures_fingerprint), so a reader
                          can tell whether the figures changed since
    corpus release        the FAERS quarters loaded when the figures were
                          measured

Both are printed with the retrieval date and a BibTeX entry, so the reference
survives outside the site: the entry carries the permalink and the identifiers,
and a later reader can open the link and compare.
"""
from __future__ import annotations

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
           checked_at: str | None = None) -> dict[str, Any]:
    return {
        "key": key,
        "fingerprint": fingerprint or "not computed",
        "corpus_release": corpus_release(corpus),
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
    """The citation block for one store-a-row signal page."""
    retrieved = retrieved_on or _today()
    mode = "primary-suspect analysis" if primary_suspect else "all suspect drugs"
    label = f"{_clean(drug)} / {_clean(event)}"
    note = (
        f"{_bibtex_release(corpus)}; signal #{signal_id}, {mode}; "
        f"figures fingerprint {fingerprint or 'not computed'}; "
        f"retrieved {retrieved}"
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
    figures as they were verified, and the citation has to say when.
    """
    retrieved = retrieved_on or _today()
    label = f"{_clean(drug)} / {_clean(event)}"
    checked = f"; checked {checked_at}" if checked_at else ""
    note = (
        f"{_bibtex_release(corpus)}; verification dossier #{dossier_id}{checked}; "
        f"figures fingerprint {fingerprint or 'not computed'}; "
        f"retrieved {retrieved}"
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
    )
