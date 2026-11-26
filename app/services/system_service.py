"""Service layer for API operations (spec §46: routes → services → repositories)."""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from app.repositories import system_repository as repo

# Phase 1.3: the audit block is built from live queries that scan the whole
# database (~15-20 s cold on 2.8 M cases). Cache it per database so the page
# stays responsive while remaining measured — values refresh every TTL.
_AUDIT_CACHE: dict[str, tuple[float, dict]] = {}
_AUDIT_TTL_SECONDS = 300


# Nothing was read, so the run summary carries no provenance. Used by the
# audit's failure branch, which must not open a connection of its own: a second
# connect (up to 5 s) would be added to the very page whose job is to report
# that the database could not be reached.
_NO_PROVENANCE = {"archive_sha256s": {}, "code_revision": None}


def clear_audit_cache() -> None:
    """Drop cached audit payloads (tests, and callers after a load)."""
    _AUDIT_CACHE.clear()


def _human_dt(iso: str | None) -> str | None:
    """ISO timestamp -> '10 Oct 2026 20:17' for display (original on hover)."""
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso))
        return dt.strftime("%d %b %Y %H:%M")
    except ValueError:
        return str(iso)


def _cache_allowed() -> bool:
    """False under pytest: integration tests mutate the database between
    requests, and a 5-minute cache would serve them stale counts."""
    return not os.environ.get("PYTEST_CURRENT_TEST")


class SystemService:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def health(self) -> tuple[dict, int]:
        """Liveness/readiness payload. 200 when DB reachable, else 503."""
        db_ok, db_error = repo.check_database(self.database_url)
        payload = {
            "status": "ok" if db_ok else "degraded",
            "service": "pharmasignal-api",
            "database": {"ok": db_ok, "error": db_error},
            "server_time": datetime.now(timezone.utc).isoformat(),
            "last_ingest": None,
        }
        if db_ok:
            try:
                payload["last_ingest"] = repo.last_ingest_run(self.database_url)
            except Exception as exc:
                payload["last_ingest"] = {"error": f"{type(exc).__name__}"[:120]}
            return payload, 200
        return payload, 503

    def data_quality(self) -> tuple[dict, int]:
        """Latest measured data-quality report (spec §7, §38).

        No report yet is a valid state (fresh database) -> 200 with
        report: null, not an error. DB unreachable -> 503.
        """
        db_ok, db_error = repo.check_database(self.database_url)
        if not db_ok:
            return {"status": "degraded",
                    "database": {"ok": False, "error": db_error},
                    "report": None}, 503
        entry = repo.latest_quality_report(self.database_url)
        if entry is None:
            return {
                "status": "ok",
                "report": None,
                "message": "No ingestion has completed yet; no quality report exists.",
            }, 200
        report = entry["report"]
        counts, audit = self._counts_and_audit(entry)
        return {
            "status": "ok",
            "report_id": entry["report_id"],
            "run_id": entry["run_id"],
            "generated_at": entry["generated_at"],
            "quarters": entry["quarters"],
            # 'partial' while its run was killed mid-flight; consumers must
            # not treat it as a complete picture.
            "report_status": report.get("status", "complete"),
            # Convenience slices for dashboards; full report stays intact.
            "stage_totals": report.get("stage_totals", {}),
            # LIVE counts (Phase 1.1): never the ingest-time snapshot, which
            # is frozen in the stored report under report.database_counts.
            "database_counts": counts,
            # Kept for provenance: what the counts were when run #N finished.
            "database_counts_at_ingest": report.get("database_counts", {}),
            "per_quarter": report.get("per_quarter", []),
            "report": report,
            "audit": audit,
        }, 200

    # ------------------------------------------------------------------
    # Phase 1.3: single, flat, documented audit schema for /data-quality.
    # ------------------------------------------------------------------
    def _counts_and_audit(self, entry: dict) -> tuple[dict, dict]:
        """Live counts + flat audit payload, computed together and cached
        together (the live counts are the expensive part: ~20-25 s cold on
        2.8 M cases because of the distinct-vocabulary scans).

        Audit schema (flat by design — the page must not dig through three
        nested copies of the same report):

            generated_at   ISO timestamp of this computation
            generated_display  human form of the above
            scope          human string naming the loaded quarters
            run            {run_id, quarters, generated_at, generated_display,
                           status} of the run whose report is served alongside
            totals         flat int/float map: parse-stage rows (summed over
                           all stored reports), live vocabulary counts, live
                           case/row counts, age/sex missingness
            invariants     [{key, label, ok, measured, expected}] — computed,
                           never decorative; ok is the real check result
            quarters       flat per-quarter rows (live, every loaded quarter)
            notes          strings: coverage caveats, missing reports

        Cached for _AUDIT_TTL_SECONDS per database_url (never under pytest).
        """
        cached = _AUDIT_CACHE.get(self.database_url)
        now = time.time()
        if _cache_allowed() and cached and now - cached[0] < _AUDIT_TTL_SECONDS:
            audit = dict(cached[1]["audit"])
            audit["run"] = self._run_summary(entry,
                                             cached[1]["run_provenance"])
            return cached[1]["counts"], audit

        try:
            counts = repo.live_quality_counts(self.database_url)
            inv = repo.invariant_counts(self.database_url)
            per_quarter = repo.per_quarter_case_stats(self.database_url)
            stage = repo.stored_stage_totals(self.database_url)
            archives = repo.archive_provenance(
                self.database_url, [q["quarter"] for q in per_quarter])
        except Exception as exc:
            error = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "totals": {}, "invariants": [], "quarters": [],
                "provenance": {"archives": [], "code_revisions": [],
                               "missing_quarters": []},
                "notes": ["Audit could not be computed; database unreachable."],
                "run": self._run_summary(entry, _NO_PROVENANCE),
            }
            return {}, error

        totals: dict[str, int | float] = {}
        # Parse-stage rows summed across all stored reports (all quarters
        # that ever wrote one; coverage is reported in notes).
        for key, val in stage["totals"].items():
            totals[key] = val
        # Live database facts.
        for key in ("cases", "cases_current", "cases_stale", "case_drugs",
                    "case_events", "signal_scores", "distinct_drugs",
                    "distinct_events", "source_quarters", "doc_chunks"):
            if counts:
                totals[key] = counts.get(key, 0)
        # Live age/sex missingness (from `cases`, complete for every quarter).
        totals["ages_missing"] = sum(q["age_missing"] for q in per_quarter)
        totals["sexes_missing"] = sum(q["sex_missing"] for q in per_quarter)
        if totals.get("cases"):
            totals["ages_missing_pct"] = round(
                100 * totals["ages_missing"] / totals["cases"], 1)
            totals["sexes_missing_pct"] = round(
                100 * totals["sexes_missing"] / totals["cases"], 1)

        rejected_total = sum(
            totals.get(k, 0)
            for k in ("demo_rejected_rows", "drug_rejected_rows", "reac_rejected_rows")
        )
        reasons_total = sum(stage["rejection_reasons"].values())

        invariants = [
            {
                "key": "dedup_one_current_per_case",
                "label": "Every case_id has exactly one current version",
                "ok": inv["dedup_case_ids_without_one_current"] == 0,
                "measured": inv["dedup_case_ids_without_one_current"],
                "expected": 0,
            },
            {
                "key": "no_orphan_rows",
                "label": "No drug/event rows without their case",
                "ok": (inv["orphan_case_drugs"] == 0
                       and inv["orphan_case_events"] == 0),
                "measured": (inv["orphan_case_drugs"] +
                             inv["orphan_case_events"]),
                "expected": 0,
            },
            {
                "key": "rejected_rows_accounted",
                "label": "Every rejected row is named by a rejection reason",
                "ok": rejected_total == reasons_total,
                "measured": rejected_total,
                "expected": reasons_total,
            },
            {
                "key": "signal_background_matches_live_n",
                "label": "Stored signals use the live current-case background N",
                "ok": (inv["background_n_distinct_values"] <= 1
                       and inv["background_n_max"] in (None, inv["current_cases"])
                       and inv["background_n_min"] in (None, inv["current_cases"])),
                "measured": inv["background_n_max"],
                "expected": inv["current_cases"],
            },
        ]

        quarters = [q["quarter"] for q in per_quarter]
        first, last = (quarters[0], quarters[-1]) if quarters else ("", "")
        recorded = {a["quarter"] for a in archives}
        provenance = {
            # Per quarter, so the page can name the exact archive behind each
            # loaded quarter rather than only "the corpus" as a whole.
            "archives": archives,
            "code_revisions": sorted({a["code_revision"] for a in archives
                                      if a["code_revision"]}),
            "missing_quarters": [q for q in quarters if q not in recorded],
        }
        notes = [
            "is_current marks the latest FDA version per case_id; superseded "
            "versions are retained, never deleted.",
            "Parse-stage rows are summed from stored per-run reports; live "
            "case/vocabulary counts are measured now.",
        ]
        if stage["quarters_missing_report"]:
            notes.append(
                "No stored parse-stage report for: "
                + ", ".join(stage["quarters_missing_report"])
                + " — their data is DB-verified, but stage totals exclude them."
            )

        # Every read above was answered, so this single-row read is safe; a
        # failure here is swallowed rather than losing the whole audit.
        run_provenance = self._run_provenance(entry)

        generated_at = datetime.now(timezone.utc).isoformat()
        audit = {
            "generated_at": generated_at,
            "generated_display": _human_dt(generated_at),
            "scope": (f"FAERS {first}-{last} ({len(quarters)} quarters)"
                      if quarters else "no quarters loaded"),
            "totals": totals,
            "invariants": invariants,
            "quarters": per_quarter,
            "quarters_covered_by_reports": stage["quarters_covered"],
            "rejection_reasons": stage["rejection_reasons"],
            "provenance": provenance,
            "notes": notes,
        }
        _AUDIT_CACHE[self.database_url] = (now, {"counts": counts,
                                                  "audit": audit,
                                                  "run_provenance": run_provenance})
        out = dict(audit)
        out["run"] = self._run_summary(entry, run_provenance)
        return counts, out

    def _run_provenance(self, entry: dict) -> dict:
        """What the served run was built from, empty when unreadable."""
        try:
            return repo.ingest_run_provenance(self.database_url,
                                              entry.get("run_id"))
        except Exception:
            return _NO_PROVENANCE

    def _run_summary(self, entry: dict, provenance: dict | None = None) -> dict:
        """Summary of the run whose report is served alongside the audit.

        ``provenance`` is supplied by the caller. The audit's failure branch
        passes ``_NO_PROVENANCE`` so it never opens a connection while the
        database is known to be failing. ``None`` means "read it now", which
        is only safe once a read has just succeeded.
        """
        report = entry.get("report") or {}
        generated_at = entry.get("generated_at") or report.get("generated_at")
        if provenance is None:
            provenance = self._run_provenance(entry)
        return {
            "run_id": entry.get("run_id"),
            "quarters": list(entry.get("quarters") or report.get("quarters") or []),
            "generated_at": generated_at,
            "generated_display": _human_dt(generated_at),
            "status": report.get("status", "complete"),
            "code_revision": provenance.get("code_revision"),
            "archive_sha256s": provenance.get("archive_sha256s", {}),
        }
