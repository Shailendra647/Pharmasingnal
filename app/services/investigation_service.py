"""Serve the investigation dossier from storage instead of recomputing it.

The panel on the signal page runs as soon as it is on screen, and before this
service every reader of every signal page paid for a full workflow run: a
rate-limit token and, while it ran, one of the global in-flight slots. Yet the
answer is deterministic — the workflow reads the pair's row from
`signal_scores` and the drug's chunks from `doc_chunks`, and computes from
those alone (app/agents/investigation.py), so the same inputs always produce
the same dossier.

Every answer is kept as an immutable copy with a permalink (`/dossiers/<id>`),
and the newest copy for a key is what a reader is served:

    ingest       scripts/precompute_dossiers.py — run as the refresh pipeline's
                 last stage — keeps the screened pair set current
    first read   a request that finds no valid stored answer computes one and
                 stores it, so the next reader does not pay again
    later reads  answered from storage; the route never touches the limiter or
                 the in-flight guard for these (app/api/__init__.py)

The permalink page renders that copy server-side, from the stored report and
the figures it was checked against, so a check can be shared, printed and
audited after the tab that produced it is closed.

`stored()` never raises: a database problem on the fast path degrades to the
normal computation, which reports its own error.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from app.config import settings
from app.repositories import dossier_repository, pool
from app.repositories.dossier_repository import (
    figures_fingerprint,
    normalize_investigation_type,
    normalize_mode,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Dossier:
    """A verified investigation report plus where this copy came from."""

    report: dict[str, Any]
    computed_at: Any = None
    corpus_revision: str = ""
    source: str = "computed"
    copy_id: int | None = None

    @property
    def permalink(self) -> str | None:
        """Where this exact answer is kept, or None if it could not be stored."""
        return f"/dossiers/{self.copy_id}" if self.copy_id else None

    def payload(self) -> dict[str, Any]:
        """The report as served, with its provenance under `dossier`.

        The stored report is not modified: provenance describes this answer,
        not the computation, so it is added on the way out.
        """
        body = dict(self.report)
        stamp = self.computed_at
        if hasattr(stamp, "isoformat"):
            stamp = stamp.isoformat(timespec="seconds")
        body["dossier"] = {
            "source": self.source,
            "computed_at": stamp,
            "corpus_revision": self.corpus_revision,
            "id": self.copy_id,
            "permalink": self.permalink,
        }
        return body


class InvestigationService:
    """Read, compute and precompute verified dossiers for a database."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or settings.database_url()

    # -- reads -------------------------------------------------------------
    def stored(self, drug: str, event: str, mode: str = "all",
               investigation_type: str = "comprehensive") -> Dossier | None:
        """The stored dossier for this key, or None when none is valid.

        Never raises: the fast path is an optimisation, and a database problem
        here is reported by the computation that follows it.
        """
        conn = None
        try:
            conn = pool.get_pooled_connection(self.database_url)
            return self.valid_dossier(conn, drug, event, mode, investigation_type)
        except Exception as exc:  # noqa: BLE001 - degrade to the slow path
            logger.warning(
                "Could not read a stored dossier for %s / %s: %s: %s",
                drug, event, type(exc).__name__, exc,
            )
            return None
        finally:
            if conn is not None:
                self._close(conn)

    def valid_dossier(self, conn, drug: str, event: str, mode: str = "all",
                      investigation_type: str = "comprehensive") -> Dossier | None:
        """Read the newest stored copy and check it against the live inputs."""
        drug = drug.strip().upper()
        event = event.strip().upper()
        key_mode = normalize_mode(mode)
        key_type = normalize_investigation_type(investigation_type)

        row = dossier_repository.signal_row(conn, drug, event, key_mode)
        if row is None:
            # No stored score row: the workflow would answer "no record", and
            # a dossier for that is not worth a copy of its own.
            return None

        copy = dossier_repository.latest_copy(conn, drug, event, key_mode, key_type)
        if copy is None:
            return None

        revision = dossier_repository.corpus_revision(conn, drug)
        if copy["corpus_revision"] != revision:
            return None
        if copy["figures_fingerprint"] != figures_fingerprint(row):
            return None

        return Dossier(
            report=copy["report"],
            computed_at=copy["computed_at"],
            corpus_revision=revision,
            source="stored",
            copy_id=int(copy["id"]),
        )

    def published(self, copy_id: int) -> dict[str, Any] | None:
        """One persisted copy, measured against the inputs that are live now.

        Reads only: the copy is never recomputed or rewritten. `still_matches`
        reports whether today's figures and label corpus are still the ones it
        was computed from, so a shared link can be honest about being a
        snapshot rather than pretending to be the live page.
        """
        conn = pool.get_pooled_connection(self.database_url)
        try:
            copy = dossier_repository.load_copy(conn, copy_id)
            if copy is None:
                return None
            live_row = dossier_repository.signal_row(
                conn, copy["drug"], copy["event"], copy["mode"])
            copy["live_figures_fingerprint"] = figures_fingerprint(live_row)
            copy["live_corpus_revision"] = dossier_repository.corpus_revision(
                conn, copy["drug"])
            copy["still_matches"] = bool(
                live_row is not None
                and copy["figures_fingerprint"] == copy["live_figures_fingerprint"]
                and copy["corpus_revision"] == copy["live_corpus_revision"]
            )
            return copy
        finally:
            self._close(conn)

    # -- computation -------------------------------------------------------
    def compute(self, drug: str, event: str, mode: str = "all",
                investigation_type: str = "comprehensive") -> Dossier:
        """Run the workflow now and keep the result for the next reader."""
        drug = drug.strip().upper()
        event = event.strip().upper()
        conn = pool.get_pooled_connection(self.database_url)
        try:
            report = self._run(conn, drug, event, mode, investigation_type)
            record = self.store(conn, drug, event, mode, investigation_type, report)
            return Dossier(
                report=report,
                computed_at=datetime.now(timezone.utc),
                corpus_revision=(record or {}).get("corpus_revision") or "",
                source="computed",
                copy_id=(record or {}).get("copy_id"),
            )
        finally:
            self._close(conn)

    def store(self, conn, drug: str, event: str, mode: str,
              investigation_type: str, report: dict[str, Any]) -> dict[str, Any] | None:
        """Keep `report` as a copy, against the inputs it was computed from.

        Best-effort by design: failing to store must not fail the request that
        produced the report; it only costs the next reader the same work.
        """
        if not report:
            return None
        drug = drug.strip().upper()
        event = event.strip().upper()
        key_mode = normalize_mode(mode)
        key_type = normalize_investigation_type(investigation_type)
        try:
            row = dossier_repository.signal_row(conn, drug, event, key_mode)
            if row is None:
                logger.warning(
                    "Not storing a dossier for %s / %s: no stored signal row "
                    "to validate it against", drug, event,
                )
                return None
            revision = dossier_repository.corpus_revision(conn, drug)
            copy_id = dossier_repository.store_copy(
                conn,
                drug=drug,
                event=event,
                mode=key_mode,
                investigation_type=key_type,
                corpus_revision=revision,
                figures_fingerprint=figures_fingerprint(row),
                signal_id=row.get("signal_id"),
                status=str(report.get("status") or "UNKNOWN"),
                figures=dossier_repository.figures_snapshot(row),
                report=report,
            )
            return {"copy_id": copy_id, "corpus_revision": revision}
        except Exception as exc:  # noqa: BLE001 - never fail the reader
            logger.warning(
                "Could not store a dossier for %s / %s: %s: %s",
                drug, event, type(exc).__name__, exc,
            )
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            return None

    # -- ingest-time sweep -------------------------------------------------
    def precompute(self, *, modes: Iterable[str] = ("all",),
                   investigation_type: str = "comprehensive",
                   limit: int = 200, drug: str | None = None,
                   force: bool = False) -> dict[str, Any]:
        """Compute and store dossiers for the pairs a page is likely to open.

        Called at the end of an ingest/refresh and by
        scripts/precompute_dossiers.py. A pair whose stored dossier is already
        valid is left alone unless `force` is set, so re-running is cheap.
        """
        stats: dict[str, Any] = {
            "candidates": 0, "computed": 0, "fresh": 0, "failed": 0,
            "failures": [],
        }
        conn = pool.get_pooled_connection(self.database_url)
        try:
            pairs = dossier_repository.select_pairs(
                conn, modes=tuple(modes), limit=limit, drug=drug)
            stats["candidates"] = len(pairs)
            for index, pair in enumerate(pairs, 1):
                try:
                    if not force and self.valid_dossier(
                        conn, pair["drug"], pair["event"], pair["mode"],
                        investigation_type,
                    ) is not None:
                        stats["fresh"] += 1
                    else:
                        report = self._run(conn, pair["drug"], pair["event"],
                                           pair["mode"], investigation_type)
                        if not report:
                            raise RuntimeError("the workflow produced no report")
                        if self.store(conn, pair["drug"], pair["event"],
                                      pair["mode"], investigation_type,
                                      report) is None:
                            raise RuntimeError("the dossier could not be stored")
                        stats["computed"] += 1
                except Exception as exc:  # noqa: BLE001 - one pair must not stop the sweep
                    stats["failed"] += 1
                    stats["failures"].append({
                        "drug": pair["drug"], "event": pair["event"],
                        "mode": pair["mode"],
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                    try:
                        conn.rollback()
                    except Exception:  # noqa: BLE001
                        pass
                if index % 50 == 0:
                    logger.info("[dossiers] %d/%d pairs processed", index, len(pairs))
        finally:
            self._close(conn)
        return stats

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _run(conn, drug: str, event: str, mode: str,
             investigation_type: str) -> dict[str, Any]:
        # Imported here so the route's module import stays light and so tests
        # that patch InvestigationWorkflow.run keep working through the class.
        from app.agents.investigation import InvestigationWorkflow

        workflow = InvestigationWorkflow(conn=conn)
        return workflow.run(
            drug=drug, event=event, mode=mode,
            investigation_type=investigation_type,
        )

    @staticmethod
    def _close(conn) -> None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - a return to the pool must not raise
            pass
