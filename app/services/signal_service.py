"""Signal and analytics service layer (spec §14–17, §46).

Business logic for signal exploration, drug and event profiling,
and dashboard statistics.
"""
from __future__ import annotations

from typing import Any

from app.config import settings
from app.repositories import signal_repository as repo
from app.repositories.signal_repository import EXPORT_COLUMNS  # noqa: F401

SCIENTIFIC_DISCLAIMER = (
    "Decision-support screening prototype based on public FAERS spontaneous reports. "
    "Signal detection indicates statistical disproportionality in voluntary reporting, "
    "not causality, incidence rates, or clinical risk probability."
)


class SignalService:
    def __init__(self, database_url: str | None = None):
        self.database_url = database_url or settings.database_url()

    def get_dashboard_stats(self) -> dict[str, Any]:
        """Aggregate statistical metrics, focus drug breakdown, and prominent signals."""
        conn = repo.connect(self.database_url)
        try:
            focus = settings.focus_drugs()
            data = repo.get_dashboard_stats(conn, focus_drugs=focus)
            data["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
            data["status"] = "ok"
            return data
        finally:
            conn.close()

    def list_signals(
        self,
        *,
        drug: str | None = None,
        event: str | None = None,
        mode: str = "all",
        screened_only: bool = False,
        prr_screen: bool | None = None,
        ror_screen: bool | None = None,
        min_cases: int = 3,
        sort_by: str = "a",
        order: str = "desc",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        """List and paginate disproportionality signals."""
        # Sanitize pagination
        try:
            page = max(1, int(page))
        except (ValueError, TypeError):
            page = 1
        try:
            page_size = max(1, min(100, int(page_size)))
        except (ValueError, TypeError):
            page_size = 25
        try:
            min_cases = max(1, int(min_cases))
        except (ValueError, TypeError):
            min_cases = 3

        if mode not in ("all", "primary_suspect"):
            mode = "all"

        if sort_by not in ("a", "case_count", "prr", "ror", "chi_square", "drug", "event"):
            sort_by = "a"

        order = "asc" if str(order).lower() == "asc" else "desc"

        conn = repo.connect(self.database_url)
        try:
            result = repo.list_signals(
                conn,
                drug=drug,
                event=event,
                mode=mode,
                screened_only=screened_only,
                prr_screen=prr_screen,
                ror_screen=ror_screen,
                min_cases=min_cases,
                sort_by=sort_by,
                order=order,
                page=page,
                page_size=page_size,
            )
            result["status"] = "ok"
            result["filters"] = {
                "drug": drug,
                "event": event,
                "mode": mode,
                "screened_only": screened_only,
                "prr_screen": prr_screen,
                "ror_screen": ror_screen,
                "min_cases": min_cases,
                "sort_by": sort_by,
                "order": order,
            }
            result["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
            return result
        finally:
            conn.close()

    def export_signals(
        self,
        *,
        drug: str | None = None,
        event: str | None = None,
        mode: str = "all",
        screened_only: bool = False,
        min_cases: int | str = 3,
        sort_by: str = "a",
        order: str = "desc",
        limit: int = 10000,
    ) -> tuple[list[dict[str, Any]], int]:
        """Rows for the CSV export plus the untruncated total behind them."""
        if mode not in ("all", "primary_suspect"):
            mode = "all"
        try:
            min_cases = max(1, int(min_cases))
        except (TypeError, ValueError):
            min_cases = 3
        conn = repo.connect(self.database_url)
        try:
            return repo.export_signals(
                conn,
                drug=drug,
                event=event,
                mode=mode,
                screened_only=screened_only,
                min_cases=min_cases,
                sort_by=sort_by,
                order=order,
                limit=limit,
            )
        finally:
            conn.close()

    def get_signal_detail(self, signal_id: int) -> tuple[dict[str, Any] | None, int]:
        """Signal detail including 2x2 contingency breakdown, sensitivity comparison, and trends."""
        conn = repo.connect(self.database_url)
        try:
            data = repo.get_signal_by_id(conn, signal_id)
            if not data:
                return {"status": "error", "message": f"Signal {signal_id} not found"}, 404
            data["status"] = "ok"
            data["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
            return data, 200
        finally:
            conn.close()

    def get_drug_profile(self, drug: str) -> tuple[dict[str, Any] | None, int]:
        """Comprehensive drug profile with roles, demographics, and top reactions."""
        if not drug or not drug.strip():
            return {"status": "error", "message": "Drug name cannot be empty"}, 400

        conn = repo.connect(self.database_url)
        try:
            data = repo.get_drug_profile(conn, drug.strip())
            if not data:
                return {
                    "status": "error",
                    "message": f"No adverse event data found for drug '{drug.strip().upper()}'"
                }, 404
            data["status"] = "ok"
            data["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
            return data, 200
        finally:
            conn.close()

    def get_event_profile(self, event: str) -> tuple[dict[str, Any] | None, int]:
        """Comprehensive event profile with demographics and top associated drugs."""
        if not event or not event.strip():
            return {"status": "error", "message": "Event term cannot be empty"}, 400

        conn = repo.connect(self.database_url)
        try:
            data = repo.get_event_profile(conn, event.strip())
            if not data:
                return {
                    "status": "error",
                    "message": f"No adverse event reports found for term '{event.strip().upper()}'"
                }, 404
            data["status"] = "ok"
            data["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
            return data, 200
        finally:
            conn.close()

    def search_drugs(self, query: str, limit: int = 10) -> dict[str, Any]:
        """Autocomplete search for drugs."""
        if not query or len(query.strip()) < 1:
            return {"status": "ok", "items": []}
        conn = repo.connect(self.database_url)
        try:
            items = repo.search_drugs(conn, query.strip(), limit=limit)
            return {"status": "ok", "items": items}
        finally:
            conn.close()

    def search_events(self, query: str, limit: int = 10) -> dict[str, Any]:
        """Autocomplete search for event terms."""
        if not query or len(query.strip()) < 1:
            return {"status": "ok", "items": []}
        conn = repo.connect(self.database_url)
        try:
            items = repo.search_events(conn, query.strip(), limit=limit)
            return {"status": "ok", "items": items}
        finally:
            conn.close()

    def get_focus_drugs(self) -> dict[str, Any]:
        """List configured focus drugs with metadata."""
        focus = list(settings.focus_drugs())
        return {
            "status": "ok",
            "focus_drugs": focus,
            "note": "Analysis filter only; never used as the statistical background (spec §5, Rule 6)."
        }
    # ------------------------------------------------------------------
    # Phase 3: page data
    # ------------------------------------------------------------------
    def get_corpus_facts(self) -> dict[str, Any]:
        """Live corpus facts for the footer colophon and page headers."""
        conn = repo.connect(self.database_url)
        try:
            facts = repo.corpus_facts(conn)
        finally:
            conn.close()
        facts["quarters"] = list(facts.get("quarters") or [])
        facts["quarter_first"] = facts["quarters"][0] if facts["quarters"] else None
        facts["quarter_last"] = facts["quarters"][-1] if facts["quarters"] else None
        return facts

    def get_drug_reactions(
        self,
        drug: str,
        *,
        sort_by: str = "a",
        order: str = "desc",
        min_cases: int | str = 3,
        page: int | str = 1,
        page_size: int = 25,
        include_admin_terms: bool = False,
        quarters: list[str] | None = None,
    ) -> dict[str, Any]:
        """One page of a drug's screened reactions, sanitized and filtered."""
        if sort_by not in repo.DRUG_REACTION_SORTS:
            sort_by = "a"
        order = "asc" if str(order).lower() == "asc" else "desc"
        try:
            min_cases = max(1, int(min_cases))
        except (TypeError, ValueError):
            min_cases = 3
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            page = 1

        conn = repo.connect(self.database_url)
        try:
            result = repo.list_drug_reactions(
                conn,
                drug,
                sort_by=sort_by,
                order=order,
                min_cases=min_cases,
                page=page,
                page_size=page_size,
                include_admin_terms=include_admin_terms,
                quarters=quarters,
            )
        finally:
            conn.close()
        # A page past the end clamps to the last page instead of showing an
        # empty table for a valid filter.
        if page > result["pages"]:
            return self.get_drug_reactions(
                drug,
                sort_by=sort_by,
                order=order,
                min_cases=min_cases,
                page=result["pages"],
                page_size=page_size,
                include_admin_terms=include_admin_terms,
                quarters=quarters,
            )
        return result
    # ------------------------------------------------------------------
    # Phase 3.3: signal detail page
    # ------------------------------------------------------------------
    def get_signal_page(self, signal_id: int) -> tuple[dict[str, Any] | None, int]:
        """Everything the signal page prints, composed from existing modules.

        The verdict here is the quarterly-history verdict from
        app.statistics.qprofile (an already-tested module), plus the checks
        this page can measure from signal_scores. Submission-burst,
        notoriety-ramp, confounding and label status belong to the verdict
        layer; they are named on the page as not evaluated rather than guessed.
        """
        from app.statistics import qprofile

        detail, status = self.get_signal_detail(signal_id)
        if status != 200 or not detail:
            return detail, status

        conn = repo.connect(self.database_url)
        try:
            rows = repo.get_pair_quarterly(conn, detail["drug"], detail["event"])
            co_events = repo.get_co_events(conn, detail["drug"], detail["event"], 10)
        finally:
            conn.close()

        series = []
        for row in rows:
            series.append({
                **row,
                "prr": qprofile.quarter_prr(
                    int(row["a"]), int(row["drug_cases"]),
                    int(row["event_cases"]), int(row["population_cases"]),
                ),
            })

        verdict = qprofile.profile_verdict(series, detail.get("prr"))

        # % of the pair's cases in which each co-reported event appears.
        pair_cases = int(detail.get("a") or 0)
        for row in co_events:
            row["share_pct"] = (
                round(100.0 * row["cases"] / pair_cases, 1) if pair_cases else None
            )

        detail["quarterly_series"] = series
        detail["quarters"] = [row["quarter"] for row in series]
        detail["series_cases"] = [int(row["a"]) for row in series]
        detail["series_prr"] = [
            (round(row["prr"], 4) if row["prr"] is not None else None) for row in series
        ]
        detail["forest_rows"] = _forest_rows(detail)
        detail["verdict"] = verdict
        detail["co_events"] = co_events
        detail["checks"] = self._signal_checks(detail, verdict, series)
        detail["verdict_view"] = _verdict_view(verdict, len(series))
        return detail, 200

    @staticmethod
    def _signal_checks(detail: dict[str, Any], verdict: dict[str, Any],
                       series: list[dict[str, Any]]) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []

        verdict_state = {
            "consistent": "pass",
            "mixed": "review",
            "elevation_is_new": "review",
            "insufficient": "insufficient",
        }.get(verdict.get("verdict"), "insufficient")
        evaluable = verdict.get("quarters_evaluable", 0)
        checks.append({
            "key": "quarterly_consistency",
            "label": "Quarterly consistency",
            "state": verdict_state,
            "measured": (
                f"elevated in {verdict.get('quarters_elevated', 0)} of "
                f"{evaluable} evaluable quarters"
                if evaluable else "no evaluable quarters"
            ),
        })

        a = int(detail.get("a") or 0)
        screened = bool(detail.get("prr_screen")) and bool(detail.get("ror_screen"))
        checks.append({
            "key": "screening",
            "label": "Screening rules",
            "state": "pass" if screened and a >= 3 else "review",
            "measured": (
                f"PRR {'≥' if detail.get('prr_screen') else '<'} 2, "
                f"ROR {'≥' if detail.get('ror_screen') else '<'} 1, "
                f"χ² {detail.get('chi_square'):.1f} (≥ 4), a = {a:,}"
                if detail.get("chi_square") is not None
                else f"a = {a:,}"
            ),
        })

        counterpart = detail.get("sensitivity_counterpart")
        if counterpart and counterpart.get("prr") is not None:
            agree = bool(counterpart.get("prr_screen"))
            checks.append({
                "key": "primary_suspect",
                "label": "Primary-suspect robustness",
                "state": "pass" if agree else "review",
                "measured": (
                    f"primary-suspect PRR {counterpart['prr']:.2f} "
                    f"({'still screens' if agree else 'does not screen'})"
                ),
            })
        else:
            checks.append({
                "key": "primary_suspect",
                "label": "Primary-suspect robustness",
                "state": "insufficient",
                "measured": "no primary-suspect analysis stored for this pair",
            })
        return checks


def _forest_rows(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """The four intervals the evidence chart plots, all from stored values."""
    rows: list[dict[str, Any]] = []

    def add(label: str, estimate, lo, hi) -> None:
        if estimate is None or lo is None or hi is None:
            return
        rows.append({"label": label, "estimate": float(estimate),
                     "lo": float(lo), "hi": float(hi)})

    add("PRR — all suspect", detail.get("prr"),
        detail.get("prr_lower"), detail.get("prr_upper"))
    add("ROR — all suspect", detail.get("ror"),
        detail.get("ror_lower"), detail.get("ror_upper"))
    counterpart = detail.get("sensitivity_counterpart") or {}
    if counterpart:
        add("PRR — primary suspect", counterpart.get("prr"),
            counterpart.get("prr_lower"), counterpart.get("prr_upper"))
        add("ROR — primary suspect", counterpart.get("ror"),
            counterpart.get("ror_lower"), counterpart.get("ror_upper"))
    return rows


def _verdict_view(verdict: dict[str, Any], quarters: int) -> dict[str, Any]:
    """Human verdict label + one sentence, from qprofile's own metrics."""
    kind = verdict.get("verdict")
    evaluable = verdict.get("quarters_evaluable", 0)
    elevated = verdict.get("quarters_elevated", 0)
    below = verdict.get("quarters_below_background", 0)
    if kind == "consistent":
        return {
            "label": "Consistent across quarters",
            "modifier": "consistent",
            "sentence": (
                f"Quarterly PRR cleared 2 in all {evaluable} quarters with enough "
                "exposure to judge, so the pooled figure is not carried by one quarter."
            ),
        }
    if kind == "elevation_is_new":
        return {
            "label": "Elevation is recent",
            "modifier": "review",
            "sentence": (
                f"The pooled PRR is elevated, but {below} of {evaluable} quarters sat "
                "at or below background and the elevation appears only at the end of "
                "the window."
            ),
        }
    if kind == "mixed":
        return {
            "label": "Mixed across quarters",
            "modifier": "review",
            "sentence": (
                f"Quarterly PRR cleared 2 in {elevated} of {evaluable} quarters and did "
                "not in the others; read the series before the pooled value."
            ),
        }
    return {
        "label": "Insufficient quarterly history",
        "modifier": "insufficient",
        "sentence": (
            f"Only {evaluable} of {quarters} quarters have enough drug exposure for a "
            "quarterly PRR, so the history cannot support or undercut the pooled figure."
        ),
    }
