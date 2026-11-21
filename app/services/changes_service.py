"""Quarter-over-quarter change report (refresh report).

Three questions, answered from stored data only:

    appeared / dropped out  did the pair clear the quarterly screen in the
                            latest quarter but not the previous one (or the
                            reverse)?
    verdicts that moved     did the quarterly-profile verdict change between
                            those two quarters?
    dossier fingerprints    did a stored dossier's label corpus or figures
                            change since the copy before it?

The verdict is `qprofile.profile_verdict` — the same check the signal page
prints as "Quarterly consistency" — run over the stored quarterly counts,
ending at each compared quarter. Nothing here runs the case-level probes of
the headline verdict layer, reads report rows, or writes anything.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.repositories import changes_repository as repo
from app.statistics import qprofile

# The diff is computed for a bounded set of pairs (deepest latest-quarter
# evidence first); the page states how many pairs it looked at instead of
# implying it covered the whole corpus.
MAX_CANDIDATE_PAIRS = 400

VERDICT_LABELS = {
    "consistent": "Consistent across quarters",
    "mixed": "Mixed quarterly history",
    "elevation_is_new": "Elevation is recent",
    "insufficient": "Insufficient evidence",
}

# Same modifier names the signal page's verdict badge uses.
VERDICT_MODIFIERS = {
    "consistent": "consistent",
    "mixed": "review",
    "elevation_is_new": "review",
    "insufficient": "insufficient",
}

MODE_LABELS = {"all": "All suspect drugs", "primary_suspect": "Primary suspect only"}


def _series(history: dict[str, dict[str, Any]], quarters: list[str]
            ) -> list[dict[str, Any]]:
    """Zero-filled quarterly series with each quarter's own PRR."""
    series: list[dict[str, Any]] = []
    for quarter in quarters:
        row = history.get(quarter, {})
        a = int(row.get("a") or 0)
        drug_cases = int(row.get("drug_cases") or 0)
        event_cases = int(row.get("event_cases") or 0)
        population = int(row.get("population_cases") or 0)
        series.append({
            "quarter": quarter,
            "a": a,
            "drug_cases": drug_cases,
            "event_cases": event_cases,
            "population_cases": population,
            "prr": qprofile.quarter_prr(a, drug_cases, event_cases, population),
        })
    return series


def _screens(row: dict[str, Any], thresholds: dict[str, Any]) -> bool:
    """Whether this quarter's figures clear the screen's own bar.

    The pair needs the case floor, the drug needs enough exposure for its
    quarterly PRR to mean anything, and that PRR must reach the elevated bar.
    """
    return (
        row["prr"] is not None
        and row["prr"] >= thresholds["elevated_prr"]
        and row["a"] >= thresholds["min_cases"]
        and row["drug_cases"] >= thresholds["min_drug_cases"]
    )


def _verdict_row(row: dict[str, Any]) -> dict[str, Any]:
    kind = row["verdict"]
    return {
        "verdict": kind,
        "label": VERDICT_LABELS.get(kind, kind),
        "modifier": VERDICT_MODIFIERS.get(kind, "insufficient"),
    }


class ChangesService:
    def __init__(self, database_url: str | None = None):
        self.database_url = database_url or settings.database_url()

    def refresh_report(self, *, limit: int = 25) -> dict[str, Any]:
        """The whole page: comparisons, bounded lists and their totals."""
        limit = max(1, min(100, int(limit)))
        thresholds = qprofile.DEFAULT_THRESHOLDS

        conn = repo.connect(self.database_url)
        try:
            quarters = repo.loaded_quarters(conn)
            refresh = repo.latest_refresh(conn)
            comparisons_available = len(quarters) >= 2
            # One extra row distinguishes "exactly limit" from "truncated".
            dossier_rows = repo.dossier_changes(conn, limit + 1)
            candidates: list[dict[str, Any]] = []
            histories: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
            if comparisons_available:
                previous, latest = quarters[-2], quarters[-1]
                candidates = repo.candidate_pairs(
                    conn, previous=previous, latest=latest,
                    min_cases=thresholds["min_cases"],
                    limit=MAX_CANDIDATE_PAIRS,
                )
                histories = repo.pair_histories(conn, candidates, quarters)
        finally:
            conn.close()

        generated = datetime.now(timezone.utc)
        report: dict[str, Any] = {
            "available": comparisons_available,
            "generated_at": generated.isoformat(timespec="seconds"),
            "generated_display": generated.strftime("%d %B %Y %H:%M UTC"),
            "quarters": {
                "previous": quarters[-2] if comparisons_available else None,
                "latest": quarters[-1] if quarters else None,
                "loaded": quarters,
            },
            "refresh": refresh,
            "thresholds": {
                "min_cases": thresholds["min_cases"],
                "elevated_prr": thresholds["elevated_prr"],
                "background_prr": thresholds["background_prr"],
                "min_drug_cases": thresholds["min_drug_cases"],
                "min_baseline_quarters": thresholds["min_baseline_quarters"],
            },
            "candidate_limit": MAX_CANDIDATE_PAIRS,
            "candidates": len(candidates),
            "screening_changes": [],
            "appeared_total": 0,
            "dropped_total": 0,
            "verdict_moves": [],
            "verdict_moves_total": 0,
            "list_limit": limit,
        }
        if len(quarters) == 0:
            report["reason"] = ("No quarter margins are stored, so quarterly "
                                "figures cannot be compared. Rebuild them with "
                                "scripts/refresh_quarter_margins.py.")
        elif not comparisons_available:
            report["reason"] = ("Only one quarter is loaded; a quarter-over-quarter "
                                "diff needs the previous quarter's scores too.")
        else:
            report["reason"] = None

        dossier_changes = dossier_rows[:limit]
        for row in dossier_changes:
            row["label_changed"] = (
                row["latest_corpus_revision"] != row["previous_corpus_revision"])
            row["figures_changed"] = (
                row["latest_figures"] != row["previous_figures"])
            row["mode_label"] = MODE_LABELS.get(row["mode"], row["mode"])
        report["dossier_changes"] = dossier_changes
        report["dossier_truncated"] = len(dossier_rows) > limit

        if not comparisons_available:
            return report

        previous_index = len(quarters) - 2
        screening: list[dict[str, Any]] = []
        appeared = dropped = 0
        moves: list[dict[str, Any]] = []
        for candidate in candidates:
            key = (candidate["drug"], candidate["event"])
            series = _series(histories.get(key, {}), quarters)
            previous_row = series[previous_index]
            latest_row = series[-1]
            pooled_prr = candidate.get("prr")

            verdict_previous = qprofile.profile_verdict(
                series[:previous_index + 1], pooled_prr, thresholds)
            verdict_latest = qprofile.profile_verdict(series, pooled_prr, thresholds)

            base = {
                "signal_id": candidate.get("signal_id"),
                "drug": candidate["drug"],
                "event": candidate["event"],
                "pooled_prr": pooled_prr,
                "prr_screen": bool(candidate.get("prr_screen")),
                "previous_a": previous_row["a"],
                "latest_a": latest_row["a"],
                "previous_prr": previous_row["prr"],
                "latest_prr": latest_row["prr"],
            }

            if _screens(latest_row, thresholds) and not _screens(previous_row, thresholds):
                appeared += 1
                screening.append({**base, "change": "appeared",
                                  "change_label": "Appeared"})
            elif _screens(previous_row, thresholds) and not _screens(latest_row, thresholds):
                dropped += 1
                screening.append({**base, "change": "dropped_out",
                                  "change_label": "Dropped out"})

            if verdict_previous["verdict"] != verdict_latest["verdict"]:
                moves.append({
                    **base,
                    "previous": _verdict_row(verdict_previous),
                    "latest": _verdict_row(verdict_latest),
                    "quarters_evaluable": verdict_latest["quarters_evaluable"],
                    "quarters_elevated": verdict_latest["quarters_elevated"],
                })

        report["screening_changes"] = screening[:limit]
        report["appeared_total"] = appeared
        report["dropped_total"] = dropped
        report["verdict_moves"] = moves[:limit]
        report["verdict_moves_total"] = len(moves)
        return report
