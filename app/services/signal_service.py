"""Signal and analytics service layer (spec §14–17, §46).

Business logic for signal exploration, drug and event profiling,
and dashboard statistics.
"""
from __future__ import annotations

import hashlib
import threading
import time
from copy import deepcopy
from typing import Any

from app.config import settings
from app.repositories import signal_repository as repo
from app.repositories import provenance_repository
from app.repositories.signal_repository import EXPORT_COLUMNS  # noqa: F401
from app.services import case_drilldown
from app.services.verdict_service import VerdictService

SCIENTIFIC_DISCLAIMER = (
    "Decision-support screening prototype based on public FAERS spontaneous reports. "
    "Signal detection indicates statistical disproportionality in voluntary reporting, "
    "not causality, incidence rates, or clinical risk probability."
)

# A Next link can carry the last row it showed, so the next page's sort starts
# there instead of sorting and discarding the rows before it. The token is an
# accelerator only: the page number stays the URL contract, and a token that
# does not belong to this query is ignored rather than rejected.
CURSOR_VERSION = "v1"


def _query_key(filters: dict[str, Any]) -> str:
    """Short digest of the query a token belongs to: its filters and its order.

    Taken from the sanitised filter set rather than from a list of arguments,
    so a filter added later is covered without a second place to remember.
    """
    canonical = "|".join(f"{name}={value!r}"
                         for name, value in sorted(filters.items()))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _parse_cursor(value: str | None, *, key: str) -> tuple[int, int] | None:
    """(a, signal_id) from a Next token, or None when it is not this query's."""
    parts = (value or "").split(".")
    if len(parts) != 4 or parts[0] != CURSOR_VERSION or parts[3] != key:
        return None
    try:
        return int(parts[1]), int(parts[2])
    except ValueError:
        return None


def _next_cursor(result: dict, *, sort_by: str, key: str) -> str | None:
    """The token a Next link carries, or None when a key would not help."""
    # A reload between the count and the page can leave `has_next` true with no
    # rows read, so the empty page is checked before the last row is taken.
    if (sort_by not in repo.CURSOR_SORTS or not result["has_next"]
            or not result["items"]):
        return None
    last = result["items"][-1]
    return ".".join((CURSOR_VERSION, str(int(last["a"])),
                     str(int(last["signal_id"])), key))


_CACHE_TTL_SECONDS = 300  # 5 minutes
_MAX_CACHE_ENTRIES = 200

# The exact total is the one number a page cannot derive from its own rows, and
# counting it scans whatever the filter matches (0.32 s on the 993,334-row
# screened view): the first thing on the list path that would outgrow the 5 s
# budget as the corpus grows. Counted once per filter set and reused for a
# minute, a walk through pages runs one COUNT(*), not one per page. A minute
# keeps a reload's new total close, and a count older than that is retaken.
_COUNT_TTL_SECONDS = 60
_COUNTED_FILTERS = ("drug", "event", "mode", "screened_only", "prr_screen",
                    "ror_screen", "min_cases")


class ProfileCache:
    """Thread-safe LRU cache with time-to-live expiration (spec §46, Phase 2)."""

    def __init__(self, max_entries: int = _MAX_CACHE_ENTRIES, ttl_seconds: float = _CACHE_TTL_SECONDS) -> None:
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._cache: dict[tuple[str, str], tuple[float, dict[str, Any], int]] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str]) -> tuple[dict[str, Any], int] | None:
        now = time.time()
        with self._lock:
            if key not in self._cache:
                return None
            ts, payload, status = self._cache[key]
            if now - ts >= self.ttl_seconds:
                del self._cache[key]
                return None
            val = self._cache.pop(key)
            self._cache[key] = val
            return deepcopy(payload), status

    def set(self, key: tuple[str, str], payload: dict[str, Any], status: int) -> None:
        now = time.time()
        with self._lock:
            if key in self._cache:
                del self._cache[key]
            elif len(self._cache) >= self.max_entries:
                # 1. Prune expired entries first
                expired = [k for k, (ts, _, _) in self._cache.items() if now - ts >= self.ttl_seconds]
                for k in expired:
                    del self._cache[k]
                # 2. If still at capacity, evict oldest entry (LRU)
                while len(self._cache) >= self.max_entries:
                    oldest_key = next(iter(self._cache))
                    del self._cache[oldest_key]
            self._cache[key] = (now, deepcopy(payload), status)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)

    def __contains__(self, key: tuple[str, str]) -> bool:
        with self._lock:
            return key in self._cache

    def __getitem__(self, key: tuple[str, str]) -> tuple[float, dict[str, Any], int]:
        with self._lock:
            return self._cache[key]


_DRUG_PROFILE_CACHE = ProfileCache()
_EVENT_PROFILE_CACHE = ProfileCache()
_COUNT_CACHE = ProfileCache(ttl_seconds=_COUNT_TTL_SECONDS)


def _count_key(filters: dict[str, Any]) -> tuple[str, str]:
    """Cache key for a filter set's total; its sort and order do not change it."""
    counted = sorted((name, filters[name]) for name in _COUNTED_FILTERS)
    return "signals", "|".join(f"{name}={value!r}" for name, value in counted)


def clear_profile_caches() -> None:
    """Clear in-memory profile caches and the cached list totals."""
    _DRUG_PROFILE_CACHE.clear()
    _EVENT_PROFILE_CACHE.clear()
    _COUNT_CACHE.clear()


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
        cursor: str | None = None,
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

        filters = {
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
        key = _query_key(filters)
        after = _parse_cursor(cursor, key=key)

        # The total is exact or it is not shown. Instead of approximating it,
        # one count per filter set is shared by the pages that filter returns.
        count_key = _count_key(filters)
        cached = _COUNT_CACHE.get(count_key)
        total = cached[0]["total"] if cached else None

        conn = repo.connect(self.database_url)
        try:
            result = repo.list_signals(conn, page=page, page_size=page_size,
                                       after=after, total=total, **filters)
            counted = total is None
            if total is not None and not result["items"] and result["page"] > 1:
                # The cached total outlived the corpus it counted, so the page
                # it asked for is past the end now: count again and show the
                # page the new number names rather than an empty table.
                result = repo.list_signals(conn, page=page, page_size=page_size,
                                           after=after, total=None, **filters)
                counted = True
            if counted:
                # Only a fresh count is stored, so an entry's minute starts
                # when it was counted, not when it was last used.
                _COUNT_CACHE.set(count_key, {"total": result["total"]}, 200)
            result["next_cursor"] = _next_cursor(result, sort_by=sort_by,
                                                key=key)
            result["status"] = "ok"
            result["filters"] = filters
            result["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
            return result
        finally:
            conn.close()

    def stream_export_signals(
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
    ):
        """The CSV export as batches, with the untruncated total.

        Owns its connection and closes it when the batches run out or the
        response is abandoned, so the route never has to release one. The count
        runs first: it is the expensive scan, and failing there is still
        answerable with a 503 instead of a truncated file.
        """
        if mode not in ("all", "primary_suspect"):
            mode = "all"
        try:
            min_cases = max(1, int(min_cases))
        except (TypeError, ValueError):
            min_cases = 3
        filters = {
            "drug": drug, "event": event, "mode": mode,
            "screened_only": screened_only, "min_cases": min_cases,
            "sort_by": sort_by, "order": order,
        }
        conn = repo.connect(self.database_url)
        try:
            total = repo.count_export_rows(conn, **filters)
        except Exception:
            conn.close()
            raise

        def batches():
            try:
                yield from repo.iter_export_rows(conn, limit=limit, **filters)
            finally:
                conn.close()

        return total, batches()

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

        drug_clean = drug.strip()
        cache_key = (self.database_url, drug_clean.upper())
        cached = _DRUG_PROFILE_CACHE.get(cache_key)
        if cached is not None:
            return cached

        conn = repo.connect(self.database_url)
        try:
            data = repo.get_drug_profile(conn, drug_clean)
            if not data:
                res = {
                    "status": "error",
                    "message": f"No adverse event data found for drug '{drug_clean.upper()}'",
                }, 404
            else:
                data["status"] = "ok"
                data["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
                res = data, 200

            _DRUG_PROFILE_CACHE.set(cache_key, res[0], res[1])
            return res
        finally:
            conn.close()

    def get_event_profile(self, event: str) -> tuple[dict[str, Any] | None, int]:
        """Comprehensive event profile with demographics and top associated drugs."""
        if not event or not event.strip():
            return {"status": "error", "message": "Event term cannot be empty"}, 400

        event_clean = event.strip()
        cache_key = (self.database_url, event_clean.upper())
        cached = _EVENT_PROFILE_CACHE.get(cache_key)
        if cached is not None:
            return cached

        conn = repo.connect(self.database_url)
        try:
            data = repo.get_event_profile(conn, event_clean)
            if not data:
                res = {
                    "status": "error",
                    "message": f"No adverse event reports found for term '{event_clean.upper()}'",
                }, 404
            else:
                data["status"] = "ok"
                data["scientific_disclaimer"] = SCIENTIFIC_DISCLAIMER
                res = data, 200

            _EVENT_PROFILE_CACHE.set(cache_key, res[0], res[1])
            return res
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

    def get_featured_presence(self, drugs: list[str],
                              events: list[str]) -> dict[str, Any]:
        """Which of the home page's featured case files this corpus can serve."""
        conn = repo.connect(self.database_url)
        try:
            return repo.featured_presence(conn, drugs, events)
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
            # Which FAERS archives the figures were built from, so a citation
            # can name them (app/services/citation.py).
            facts["archives"] = provenance_repository.archive_provenance(
                conn, facts["quarters"])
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

        The headline verdict comes from the Phase 4 verdict layer
        (app/services/verdict_service), which runs the already-tested modules
        for this one pair — qprofile's quarterly verdict, regime's burst and
        ramp flags, the confounding probe and the SIDER label reference — and
        records the metrics and thresholds behind every check it prints.
        """
        from app.statistics import qprofile

        detail, status = self.get_signal_detail(signal_id)
        if status != 200 or not detail:
            return detail, status

        conn = repo.connect(self.database_url)
        try:
            rows = repo.get_pair_quarterly(conn, detail["drug"], detail["event"])
            co_events = repo.get_co_events(conn, detail["drug"], detail["event"], 10)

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
            bundle = _verdict_service().verdict_for_pair(
                conn, detail, series, verdict)
        finally:
            conn.close()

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
        detail["checks"] = bundle["checks"] + self._robustness_checks(detail)
        detail["verdict_view"] = bundle["headline"]
        detail["verdict_bundle"] = bundle
        return detail, 200

    def get_case_cell(self, detail: dict[str, Any], *, cell: str = "a",
                      page: int | str = 1,
                      page_size: int = case_drilldown.PAGE_SIZE
                      ) -> dict[str, Any]:
        """One masked page of the reports behind a 2x2 cell of this signal.

        Totals come from the stored row's own cells, so the page count agrees
        with the arithmetic table even for the background cell (d), which is
        never counted live. The rows themselves are read with the signal's own
        mode, which is what the stored cells measured.
        """
        if cell not in case_drilldown.CELL_KEYS:
            cell = "a"
        # The stored 2x2 cells are integers; None (an unscored cell) counts 0.
        total = max(0, int(detail.get(cell) or 0))

        pages = case_drilldown.page_count(total, page_size)
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            page = 1
        page = min(page, pages)

        rows: list[dict[str, Any]] = []
        if total:
            conn = repo.connect(self.database_url)
            try:
                rows = repo.case_cell_rows(
                    conn, detail["drug"], detail["event"], cell,
                    primary_suspect_mode=bool(detail.get("primary_suspect_mode")),
                    limit=page_size,
                    offset=(page - 1) * page_size,
                )
            finally:
                conn.close()

        return case_drilldown.build_page(
            cell,
            counts={key: detail.get(key) for key in case_drilldown.CELL_KEYS},
            total=total,
            page=page,
            page_size=page_size,
            rows=[case_drilldown.present(row) for row in rows],
        )

    @staticmethod
    def _robustness_checks(detail: dict[str, Any]) -> list[dict[str, Any]]:
        """Checks measured from signal_scores alone (the verdict layer adds
        the rest)."""
        checks: list[dict[str, Any]] = []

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


_VERDICT_SERVICE: VerdictService | None = None
_VERDICT_SERVICE_LOCK = threading.Lock()


def _verdict_service() -> VerdictService:
    """One process-wide verdict service, so its per-pair cache is reused."""
    global _VERDICT_SERVICE
    if _VERDICT_SERVICE is None:
        with _VERDICT_SERVICE_LOCK:
            if _VERDICT_SERVICE is None:
                _VERDICT_SERVICE = VerdictService()
    return _VERDICT_SERVICE
