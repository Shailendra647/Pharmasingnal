"""Phase 4 verdict layer: one auditable headline per drug-event pair.

The statistics already exist as separate, tested modules — this service runs
them for a single pair and maps their outputs onto one verdict in the priority
order the brief fixes:

  1 reporting artifact        regime.bulk_single_event
  2 reporting-driven magnitude regime.notoriety_ramp
  3 non-adverse-event term     utilization/administration or disease-flare
  4 possibly confounded        confounding probe: co-event or treatment-failure
                               enrichment >= 1.5x with a pair share >= 10%
  5 recent-quarter elevation   qprofile.elevation_is_new
  6 consistent across quarters qprofile.consistent
  7 insufficient evidence      anything the modules cannot judge

Nothing here recomputes a statistic: qprofile owns the quarterly verdict,
regime owns the burst/ramp flags, confounding owns the enrichment probe, and
the label status comes from the SIDER reference files when they are present.
Each conclusion carries the measured values and the thresholds that produced
it, so a verdict can be audited without re-deriving it.

The two database-heavy parts (single-event counts, enrichment probe) are cached
per pair: each costs seconds on the live eight-quarter database, and a detail
page is visited more than once.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from app.repositories import signal_repository as repo
from app.statistics import confounding, qprofile, regime

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_DIR = PROJECT_ROOT / "data" / "reference"

SIDER_ATTRIBUTION = "SIDER 4.1, EMBL-EBI (CC BY-SA 4.0)"
SIDER_COVERAGE_NOTE = (
    "SIDER covers about 1,300 drugs; a pair it does not list is unknown, "
    "never a proven absence"
)

# The priority list the brief fixes. Machine-readable so the headline can be
# checked against the reasons it came from.
VERDICT_PRIORITY = (
    "artifact",
    "reporting_pattern",
    "non_adverse_term",
    "confounded",
    "elevation_is_new",
    "consistent",
    "insufficient",
)

# Thresholds used for the checks that take one, named so the page can print
# them and a reader can disagree with the choice rather than guess it.
CHECK_THRESHOLDS = {
    "burst": dict(regime.DEFAULT_THRESHOLDS),
    "confounding": {"min_enrichment": 1.5, "min_share": 0.10},
    "quarterly": dict(qprofile.DEFAULT_THRESHOLDS),
}


# ---------------------------------------------------------------------------
# SIDER reference
# ---------------------------------------------------------------------------
_reference_lock = threading.Lock()
_reference_cache: dict[str, dict[str, Any] | None] = {}


def load_label_reference(reference_dir: Path | str | None = None
                         ) -> dict[str, Any] | None:
    """Parse SIDER into {label_pairs, indication_pairs, drug_vocabulary}.

    Returns None when the reference files are absent — the caller then says
    labels cannot be judged instead of claiming anything about them. Parsed
    once per directory and cached: ~140k pairs and ~14k indications.
    """
    directory = Path(reference_dir or REFERENCE_DIR)
    key = str(directory)
    with _reference_lock:
        if key in _reference_cache:
            return _reference_cache[key]

    names_path = directory / "drug_names.tsv"
    se_path = directory / "meddra_all_se.tsv.gz"
    ind_path = directory / "meddra_all_indications.tsv.gz"
    if not all(p.exists() for p in (names_path, se_path, ind_path)):
        with _reference_lock:
            _reference_cache[key] = None
        return None

    names: dict[str, str] = {}
    with names_path.open(encoding="utf-8") as handle:
        for line in handle:
            cid, _, name = line.rstrip("\n").partition("\t")
            if cid and name:
                names[cid] = name.upper()

    def pairs(path: Path, kind_idx: int, name_idx: int) -> set[tuple[str, str]]:
        out: set[tuple[str, str]] = set()
        import gzip
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                parts = line.rstrip("\n").split("\t")
                if len(parts) <= max(kind_idx, name_idx):
                    continue
                if parts[kind_idx] != "PT":   # PT-level terms only
                    continue
                drug = names.get(parts[0])
                if drug:
                    out.add((drug, parts[name_idx].upper()))
        return out

    reference = {
        "label_pairs": pairs(se_path, kind_idx=3, name_idx=5),
        "indication_pairs": pairs(ind_path, kind_idx=4, name_idx=6),
        "drug_vocabulary": set(names.values()),
        "source": SIDER_ATTRIBUTION,
        "directory": str(directory),
    }
    with _reference_lock:
        _reference_cache[key] = reference
    return reference


def label_status(drug: str, event: str,
                 reference: dict[str, Any] | None) -> dict[str, Any]:
    """Whether the pair appears in SIDER's label-derived pairs."""
    if not reference:
        return {
            "state": "reference_missing",
            "label": "Label status",
            "measured": "SIDER reference files are not installed",
            "sentence": (
                "No label reference on this machine, so whether the reaction is "
                "listed on a label cannot be judged here."
            ),
        }
    drug = drug.upper()
    if drug not in reference["drug_vocabulary"]:
        return {
            "state": "drug_not_in_reference",
            "label": "Label status",
            "measured": "drug not in SIDER vocabulary — cannot judge",
            "sentence": (
                "This drug is outside SIDER's vocabulary, so its label coverage "
                "is unknown rather than absent."
            ),
        }
    if (drug, event.upper()) in reference["label_pairs"]:
        return {
            "state": "listed",
            "label": "Label status",
            "measured": "listed in SIDER label data",
            "sentence": (
                "The reaction appears among this drug's SIDER label-derived "
                "event pairs."
            ),
        }
    return {
        "state": "not_listed",
        "label": "Label status",
        "measured": "not listed in SIDER label data",
        "sentence": (
            "The reaction is not among this drug's SIDER label-derived pairs. "
            + SIDER_COVERAGE_NOTE + "."
        ),
    }


# ---------------------------------------------------------------------------
# per-pair cache for the two expensive lookups
# ---------------------------------------------------------------------------
class _PairCache:
    def __init__(self, ttl_seconds: float = 3600.0, max_entries: int = 256):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._data: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple[str, ...]) -> dict[str, Any] | None:
        with self._lock:
            hit = self._data.get(key)
            if not hit:
                return None
            stored_at, value = hit
            if time.time() - stored_at > self.ttl:
                self._data.pop(key, None)
                return None
            return value

    def put(self, key: tuple[str, ...], value: dict[str, Any]) -> None:
        with self._lock:
            if len(self._data) >= self.max_entries:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.time(), value)


# ---------------------------------------------------------------------------
# verdict composition
# ---------------------------------------------------------------------------
def _quarters_with_history(series: list[dict[str, Any]]) -> int:
    return sum(1 for row in series if int(row.get("a") or 0) > 0)


def _headline(kind: str, sentence: str) -> dict[str, str]:
    labels = {
        "artifact": ("Reporting artifact", "artifact"),
        "reporting_pattern": ("Magnitude driven by reporting", "review"),
        "non_adverse_term": ("Not an adverse-event term", "review"),
        "confounded": ("Review as possibly confounded", "review"),
        "elevation_is_new": ("Elevation is recent", "review"),
        "consistent": ("Consistent across quarters", "consistent"),
        "insufficient": ("Insufficient evidence", "insufficient"),
    }
    label, modifier = labels[kind]
    return {"key": kind, "label": label, "modifier": modifier,
            "sentence": sentence}


def _quarterly_sentence(quarterly: dict[str, Any]) -> str:
    kind = quarterly.get("verdict")
    evaluable = quarterly.get("quarters_evaluable", 0)
    elevated = quarterly.get("quarters_elevated", 0)
    below = quarterly.get("quarters_below_background", 0)
    if kind == "consistent":
        return (f"Quarterly PRR cleared 2 in all {evaluable} quarters with "
                "enough exposure to judge, so the pooled figure is not carried "
                "by one quarter.")
    if kind == "elevation_is_new":
        return (f"The pooled PRR is elevated, but {below} of {evaluable} "
                "quarters sat at or below background and the elevation appears "
                "only at the end of the window.")
    if kind == "mixed":
        return (f"Quarterly PRR cleared 2 in {elevated} of {evaluable} quarters "
                "and did not in the others; read the series before the pooled "
                "value.")
    return (f"Only {evaluable} quarters have enough drug exposure for a "
            "quarterly PRR, so the history cannot support or undercut the "
            "pooled figure.")


class VerdictService:
    """Compose the headline verdict for one pair from the existing modules."""

    def __init__(self, reference_dir: Path | str | None = None,
                 cache: _PairCache | None = None) -> None:
        self.reference_dir = reference_dir
        self.cache = cache or _PairCache()

    # -- expensive, cached --------------------------------------------------
    def _augment(self, conn, drug: str, event: str, a: int,
                 prr: float | None) -> dict[str, Any]:
        # The database is part of the key: one process can serve more than one
        # (the tests do), and a cached probe must never leak across them.
        key = (str(getattr(conn, "dsn", "")), drug, event)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        reference = load_label_reference(self.reference_dir)
        singles = repo.pair_single_event_counts(conn, drug, event)
        probe = confounding.score_pair(
            conn, drug, event, a, prr,
            indication_pairs=(reference or {}).get("indication_pairs"),
            min_enrichment=CHECK_THRESHOLDS["confounding"]["min_enrichment"],
            min_share=CHECK_THRESHOLDS["confounding"]["min_share"],
        )
        value = {"singles": singles, "probe": probe, "reference": reference}
        self.cache.put(key, value)
        return value

    # -- public -------------------------------------------------------------
    def verdict_for_pair(self, conn, detail: dict[str, Any],
                         series: list[dict[str, Any]],
                         quarterly: dict[str, Any]) -> dict[str, Any]:
        drug = str(detail["drug"])
        event = str(detail["event"])
        a = int(detail.get("a") or 0)
        augmented = self._augment(conn, drug, event, a, detail.get("prr"))
        singles = augmented["singles"]
        probe = augmented["probe"]
        reference = augmented["reference"]

        # regime needs the pair's single-event share per quarter
        regime_series = []
        for row in series:
            extra = singles.get(row["quarter"], {})
            regime_series.append({
                **row,
                "drug": drug,
                "event": event,
                "single_event_cases": int(extra.get("single_event_cases", 0)),
            })
        regime_flags = regime.evaluate_pair(regime_series, CHECK_THRESHOLDS["burst"])
        bulk = next((f for f in regime_flags
                     if f["flag"] == "bulk_single_event"), None)
        ramp = next((f for f in regime_flags
                     if f["flag"] == "notoriety_ramp"), None)

        label = label_status(drug, event, reference)
        is_utilization = event in confounding.NON_ADVERSE_EVENT_TERMS
        is_disease_flare = event in confounding.DISEASE_FLARE_EVENT_TERMS

        analysed_quarters = _quarters_with_history(series)
        history_short = analysed_quarters < 3

        conclusions: list[dict[str, Any]] = []

        conclusions.append({
            "key": "burst",
            "label": "Submission burst",
            "state": "review" if bulk else ("insufficient" if history_short
                                            else "pass"),
            "measured": (bulk["reason"] if bulk else
                         ("no single-event burst in the latest quarter"
                          if not history_short else
                          "too few quarters to call a burst")),
            "metrics": bulk["metrics"] if bulk else None,
            "thresholds": CHECK_THRESHOLDS["burst"],
        })
        conclusions.append({
            "key": "notoriety",
            "label": "Notoriety ramp",
            "state": "review" if ramp else ("insufficient" if history_short
                                            else "pass"),
            "measured": (ramp["reason"] if ramp else
                         ("the event share of the drug's reports has not ramped"
                          if not history_short else
                          "too few quarters to call a ramp")),
            "metrics": ramp["metrics"] if ramp else None,
            "thresholds": CHECK_THRESHOLDS["burst"],
        })
        conclusions.append({
            "key": "non_adverse_term",
            "label": "Adverse-event vocabulary",
            "state": "review" if (is_utilization or is_disease_flare) else "pass",
            "measured": (
                f"{event} is a "
                + ("utilisation/administration term"
                   if is_utilization else "disease-flare term")
                + " — reporting use or the disease, not harm from the drug"
                if (is_utilization or is_disease_flare)
                else f"{event} is an adverse-event term"
            ),
            "metrics": {"utilization": is_utilization,
                        "disease_flare": is_disease_flare},
            "thresholds": None,
        })
        conclusions.append({
            "key": "confounding",
            "label": "Confounding by indication",
            "state": "review" if probe.flagged else "pass",
            "measured": (
                "; ".join(probe.reasons) if probe.flagged else
                "co-event enrichment "
                f"{probe.coevent.enrichment if probe.coevent.enrichment is not None else 'n/a'}x, "
                "treatment-failure "
                f"{probe.treatment_failure.enrichment if probe.treatment_failure.enrichment is not None else 'n/a'}x"
            ),
            "metrics": {
                "pair_cases": probe.pair_cases,
                "drug_cases": probe.drug_cases,
                "coevent": probe.coevent.__dict__,
                "treatment_failure": probe.treatment_failure.__dict__,
            },
            "thresholds": CHECK_THRESHOLDS["confounding"],
        })
        conclusions.append({
            "key": "label",
            "label": label["label"],
            "state": {"listed": "pass",
                      "not_listed": "review",
                      "drug_not_in_reference": "insufficient",
                      "reference_missing": "insufficient"}[label["state"]],
            "measured": label["measured"],
            "sentence": label["sentence"],
            "metrics": None,
            "thresholds": None,
        })
        conclusions.append({
            "key": "quarterly",
            "label": "Quarterly consistency",
            "state": {"consistent": "pass",
                      "mixed": "review",
                      "elevation_is_new": "review",
                      "insufficient": "insufficient"}.get(
                          quarterly.get("verdict"), "insufficient"),
            "measured": (
                f"elevated in {quarterly.get('quarters_elevated', 0)} of "
                f"{quarterly.get('quarters_evaluable', 0)} evaluable quarters"
                if quarterly.get("quarters_evaluable")
                else "no evaluable quarters"
            ),
            "metrics": quarterly,
            "thresholds": CHECK_THRESHOLDS["quarterly"],
        })

        # ---- headline ----------------------------------------------------
        if bulk:
            headline = _headline("artifact", bulk["reason"] + ".")
        elif ramp:
            headline = _headline("reporting_pattern", ramp["reason"] + ".")
        elif is_utilization or is_disease_flare:
            headline = _headline(
                "non_adverse_term",
                f"{event} is "
                + ("a utilisation/administration term, not an adverse reaction: "
                   "the pair counts reports of use, not of harm."
                   if is_utilization else
                   "a disease-flare term: the pair reports the treated disease "
                   "getting worse, which confounding by indication produces by "
                   "construction."),
            )
        elif probe.flagged:
            headline = _headline("confounded", probe.reasons[0] + ".")
        elif quarterly.get("verdict") == "elevation_is_new":
            headline = _headline("elevation_is_new", _quarterly_sentence(quarterly))
        elif quarterly.get("verdict") == "consistent":
            headline = _headline("consistent", _quarterly_sentence(quarterly))
        else:
            headline = _headline("insufficient", _quarterly_sentence(quarterly))

        return {
            "headline": headline,
            "conclusions": conclusions,
            "checks": [
                {
                    "key": c["key"],
                    "label": c["label"],
                    "state": ("pass" if c["state"] == "pass" else
                              "insufficient" if c["state"] == "insufficient"
                              else "review"),
                    "measured": c["measured"],
                }
                for c in conclusions
            ],
            "label": label,
            "regime_flags": regime_flags,
            "confounding": {
                "flagged": probe.flagged,
                "reasons": probe.reasons,
                "coevent": probe.coevent.__dict__,
                "treatment_failure": probe.treatment_failure.__dict__,
            },
            "priority": list(VERDICT_PRIORITY),
            "thresholds": CHECK_THRESHOLDS,
            "reference": ("SIDER" if reference else "not installed"),
        }
