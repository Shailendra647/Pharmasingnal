# 01 — Data truth (Phase 1)

Status: **Phase 1 complete** (branch `ux-redesign`). Every claim below was verified with
read-only SQL, the Flask test client, or `pytest` on 2026-11-01. Where the brief and the
code disagreed, the code won and is quoted.

---

## 1.1 Case-count contradiction — hypothesis **disproven**, no repair needed

**Brief's hypothesis:** ingestion run #10 (`quarters=["2025q4"]`, 2026-10-10) re-flagged
`is_current` only within its own quarter, partially undoing cross-quarter dedup.

**Measured (read-only SQL against the live database):**

| Check | Result |
|---|---|
| case_ids with ≠ 1 current row (`GROUP BY case_id HAVING count(*) FILTER (WHERE is_current) <> 1`) | **0** |
| `count(*) WHERE is_current` vs `count(DISTINCT case_id)` | 2,831,775 = 2,831,775 |
| total rows / current / stale | 3,236,977 / 2,831,775 / 405,202 |
| per-quarter current counts vs README table | all 8 quarters match exactly (2024q1 338,828 … 2025q4 385,288) |

The dedup invariant **holds**. `is_current` is correct; the database does not need repair,
and **no repair command is required** — nothing to run, nothing was re-ingested.

**Root cause of the contradiction:** `SystemService.data_quality()` returned
`report.get("database_counts")` — a snapshot written when run #10 *finished*
(2026-10-10 20:17), which predates the current state of the database. The stored snapshot
still reads `cases_current = 3,201,449`, `cases_stale = 35,528`, `signal_scores = 607,531`.
The page and API were serving frozen history as if it were "now".

**Background-N warning check (brief asked for this explicitly):** `signal_scores`
`count(DISTINCT background_n) = 1`, min = max = **2,831,775** = live current-case count.
Stored signals were computed against the correct N. A recompute would *not* be needed.

**Dedup code path (verified, not assumed):**
`scripts/run_ingestion.py::_dedup_pass` → `_loaded_quarter_dirs` reads
`SELECT DISTINCT source_quarter FROM cases` (every loaded quarter, line 84) and refuses
loudly if any quarter's DEMO files are missing (`loader.apply_dedup` docstring +
`test_missing_demo_files_for_loaded_quarter_fails_loudly`). The regression test the brief
asked for **already exists** and passes: `tests/integration/test_ingestion.py::test_partial_run_does_not_demote_other_quarters`
(re-ingests 2024q1 alone after loading q1+q2 and asserts the invariant still holds).

**Fix applied:** `/api/data-quality` now returns **live** counts
(`system_repository.live_quality_counts` → `loader.database_counts` against current DB
state) and keeps the ingest-time snapshot separately under `database_counts_at_ingest`
for provenance.

---

## 1.2 Signal table size mismatch — explained, no numbers changed

Measured:

| Figure | Value | Source |
|---|---|---|
| `signal_scores` total rows | 2,139,259 | `count(*)` |
| … period='all', all-suspect | **1,735,502** | = dashboard "Pairs Evaluated" = README table |
| … period='all', primary-suspect mode | 403,757 | PS sensitivity run |
| `prr_screen` / `ror_screen` (all-suspect) | 1,040,362 / 1,148,975 | = dashboard tiles = README |
| distinct drugs / events in scored pairs | 13,887 / 11,506 | dashboard subtext |

- **Dashboard numbers are live queries** (`signal_repository.get_dashboard_stats`,
  `WHERE period = 'all' AND NOT primary_suspect_mode`) and agree with the table and the
  README to the row. Nothing was hard-coded.
- The **607,531** in the API was the same ingest-time snapshot bug as 1.1
  (`report.database_counts.signal_scores` frozen at 2026-10-10). It is now live
  (2,139,259) with the old value preserved in `database_counts_at_ingest`.
- The two "drugs" figures measure different things and are now labelled (1.4):
  13,887 = drugs appearing in ≥3-case screened pairs; 98,689 = all normalized drugs
  in `case_drugs`. The corpus figure is a live `COUNT(DISTINCT drug_normalized)`
  added to `get_dashboard_stats` — it is not a fallback constant, so it cannot
  drift from the database.

---

## 1.3 Data Quality page read the wrong keys — rebuilt around a flat audit schema

**Root causes (all confirmed in `app/templates/data_quality.html` before the fix):**

1. Template read `report.stage_totals.missing_age / .unparseable_age / .unknown_sex /
   .distinct_normalized_drugs / .distinct_normalized_events` — **none of those keys
   exist** (real keys: `ages_missing`, `ages_unparseable`, `sexes_unknown`,
   `distinct_drugs`, `distinct_events`), so Jinja `|default(0)` rendered zeros next to
   "PIPELINE VERIFIED".
2. "Run #" read `report.run_id`, which is not inside the stored report document → blank.
3. Per-quarter table read `report.per_quarter` = **the latest run only** (2025q4), not all
   loaded quarters.
4. "PIPELINE VERIFIED" was a hard-coded badge — decorative.
5. Orphans were hard-coded `0 / 0`.

**Fix — one flat, documented schema.** `SystemService._counts_and_audit()` now returns:

```
audit.generated_at / generated_display   ISO + human ("01 Nov 2026 21:11")
audit.scope                              "FAERS 2024q1-2025q4 (8 quarters)"
audit.run                                {run_id, quarters, generated_at, generated_display, status}
audit.totals                             flat map: parse-stage rows summed over all stored
                                         reports + live case/vocabulary counts + live age/sex
audit.invariants                         [{key, label, ok, measured, expected}] — computed
audit.quarters                           live rows for every loaded quarter
audit.notes                              coverage caveats (e.g. "No stored parse-stage
                                         report for: 2024q3")
```

The page renders only `dq.audit` (route now passes the full payload). The badge is
computed from `invariants`: green only when all pass, otherwise red
(`CHECK FAILED: n of m — <failing label>`). A new `.badge-critical` style was added.

**Live values now shown (verified against the running app):**
current 2,831,775 · stale 405,202 · age missing 1,293,931 (45.7%) · sex missing 606,625
(21.4%) · ages unparseable 3,530 (stored reports; excludes 2024q3) · distinct drugs
98,689 · distinct events 18,607 · per-quarter table has all 8 quarters.

**Reconciliation evidence:** live `age_years IS NULL` for 2025q4 = 147,861 = the report's
`ages_missing` 147,796 + `ages_unparseable` 65 **exactly** — the live and parse-time
numbers agree.

**The four invariants, measured today:** dedup = 0 ✓ · orphans = 0 ✓ · rejected rows ==
named rejection reasons ✓ · stored background N == live current-case count (2,831,775) ✓
→ badge reads **PIPELINE VERIFIED (4/4 checks)**. The brief expected a red badge "until
1.1 is repaired"; 1.1 needs no repair, so green is the honest result. The failing branch
is implemented in the template and the test asserts the badge always matches the
measured invariant state (`assert "CHECK FAILED" in html` when any invariant fails,
`PIPELINE VERIFIED` otherwise). The red branch itself was exercised manually by
forcing `ok=False` in one payload during development; it is **not** covered by an
automated test — flagging that honestly as a small gap.

**Performance (measured):** the audit runs whole-table scans (distinct vocabulary
4–10 s each, orphan NOT EXISTS 5–10 s each) — cold build **34.9 s** on the live
2.8 M-case database, warm hit **0.011 s**. Counts and audit are cached together for
300 s per `DATABASE_URL`, and the cache is **disabled under pytest** (`PYTEST_CURRENT_TEST`)
so integration tests can never read stale values after mutating the database.

---

## 1.4 Small bugs — fixed

| Bug | Root cause | Fix |
|---|---|---|
| 2×2 TOTAL clipped ("2,831,77…") | `.contingency-grid` last column `100px` + `overflow:hidden` (index.css:548) | column → `150px`, `.c-cell { white-space: nowrap }` |
| χ² without separators | `"%.1f"/"%.2f"` formats in 6 templates | `"{:,.1f}"/"{:,.2f}"` (signal_detail ×3, signals, event_detail, drug_detail, dashboard) |
| Raw ISO timestamps | `Generated at: {{ report.generated_at }}` | human "10 Oct 2026 20:17" with `title=` holding the ISO original |
| Odd y-axis ticks (0/630/1260/1909) | `gridTicks = [0, maxY*0.33, maxY*0.66, maxY]` in app.js | `niceTicks()` (1/2/5 × 10ⁿ steps), grouped tick labels, axis caption "Cases per quarter" |
| Dashboard "13,887 drugs" vs DQ "98,689 drugs" | two different vocabularies, both unlabelled | dashboard: "13,887 drugs with ≥3-case pairs • 11,506 events (pairs that passed screening, not the full 98,689-drug corpus)"; DQ: "all normalized …" |
| "Evaluated against full background N — never the statistical background" | confusing copy (brief Phase 5 flagged it, fixed early here) | "Compared against all 2,831,775 current reports, not just this drug's." |
| Focus-drug card raw counts | `{{ fd.total_pairs }}` ungrouped | grouped; also fixed a latent **crash**: `max_cases = None` → `TypeError` → dashboard 500 on any DB with zero scored pairs |

---

## 1.5 Regression tests

`tests/integration/test_data_truth.py` — 9 tests, all passing:

1. `test_data_quality_counts_are_live_not_frozen_snapshot` (1.1)
2. `test_dedup_invariant_holds_after_fixture_ingestion` (1.1)
3. `test_dashboard_pairs_match_signal_scores_table` (1.2)
4. `test_audit_schema_is_flat_and_measured` (1.3, cross-checked against direct SQL)
5. `test_data_quality_page_reads_correct_keys` (1.3: Run #, no wrong-key zeros,
   badge computed, all quarters, human timestamps)
6. `test_data_quality_page_renders_on_empty_database` (1.3 empty state)
7. `test_signal_detail_groups_chi_square_and_grand_total` (1.4; seeds its own row and
   deletes it — the test database is session-scoped and state leaks across modules)
8. `test_chart_axis_uses_nice_ticks` (1.4)
9. `test_contingency_total_column_wide_enough` (1.4)

---

## Verification log

| Command | Result |
|---|---|
| `pytest tests/integration/test_data_truth.py -q` | 9 passed |
| `pytest -q` (full suite) | **506 passed**, exit 0 (includes `test_workflow_figures_drift*` — untouched and green) |
| Live smoke: `SystemService.data_quality()` (cache cleared) | cold 34.9 s, warm 0.011 s; 4/4 invariants pass |
| Live smoke: `GET /data-quality` | 200; badge PIPELINE VERIFIED; "Run #10" present; **3,201,449 absent**; **2,831,775 present**; 8 quarter rows |
| Live smoke: `GET /` (dashboard) | 200 after None-guard fix; label present |
| Live smoke: `GET /signals` | 200 |
| `python -m py_compile` on changed modules | OK |
| `node --check app/static/js/app.js` | OK (single `niceTicks`, old `maxY*0.33` gone) |

## What still needs your decision

1. **Nothing to approve for 1.1** — no repair command exists to run; the data was never
   broken. If you want, you can re-verify with the two SQL checks in the 1.1 table.
2. **First `/data-quality` hit after a cold start takes ~35 s** (whole-table scans). TTL
   is 300 s. Options: keep as-is (recommended for now), shorten/lengthen TTL, or move the
   audit to a scheduled precompute in a later phase.
3. Uncommitted changes from **earlier, unrelated work** in this checkout
   (`app/api/__init__.py` path-routing hunks, `app/static/js/app.js` escapeHtml hunks,
   signal service/repository caching, `tests/conftest.py` CI helpers, `.github/workflows/tests.yml`,
   `tests/unit/test_ci_gate.py`, `test_profile_demographics.py`, `test_api_routing.py`,
   `test_signal_service_cache.py`, `screenshots/`) were **left uncommitted** — I staged
   only my Phase 1 hunks in those two files. Tell me if you want them committed separately.
4. Phase 2 (design system) has **not** been started, per instructions.

## Commits on `ux-redesign`

| Commit | Scope |
|---|---|
| `6aaeb35` | Phase 0 recon (`docs/ux/00-recon.md`) |
| `44a735a` | 1.1–1.3 live counts + measured audit schema + scoped labels |
| `7a298f1` | 1.4 grouped numbers, nice axis ticks, unclipped 2×2 total, None crash |
| this commit | 1.5 regression tests + this report |

1.1–1.3 landed as one commit because they are the same code path:
`SystemService._counts_and_audit` computes the live counts and the audit in a
single function, so splitting them would have produced commits that do not run.