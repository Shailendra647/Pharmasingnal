# Phase 4 — Verdict layer (backend)

Status: **verdict service built and wired into the signal panel.** No new
endpoints, no migration, no batch stage yet.

Date: 2026-11-14 · Branch: `ux-redesign` · Commit: `51aabf1`

## What it is

`app/services/verdict_service.py` runs the modules that already own the
statistics — `regime.py`, `qprofile.py`, `confounding.py` — for one pair, and
maps their outputs onto the one headline the brief fixes, in the brief's order:

| Priority | Verdict | Comes from |
|---|---|---|
| 1 | **Reporting artifact** | `regime.evaluate_pair` → `bulk_single_event` |
| 2 | **Magnitude driven by reporting** | `regime.evaluate_pair` → `notoriety_ramp` |
| 3 | **Not an adverse-event term** | the event is in `NON_ADVERSE_EVENT_TERMS` or `DISEASE_FLARE_EVENT_TERMS` |
| 4 | **Review as possibly confounded** | `confounding.score_pair` flagged (co-event or treatment-failure enrichment ≥ 1.5× with pair share ≥ 10%) |
| 5 | **Elevation is recent** | `qprofile.profile_verdict` → `elevation_is_new` |
| 6 | **Consistent across quarters** | `qprofile.profile_verdict` → `consistent` |
| 7 | **Insufficient evidence** | anything the modules cannot judge |

Every conclusion returned with the headline carries its own measurement, its
metrics and the thresholds that produced it, so the verdict can be audited
without re-deriving it. The panel prints six of them as checks:

```
Submission burst · Notoriety ramp · Adverse-event vocabulary ·
Confounding by indication · Label status · Quarterly consistency
```

plus the two the page could already measure (Screening rules, Primary-suspect
robustness), which stay in `SignalService._robustness_checks`.

### Label status

`load_label_reference` parses SIDER's PT-level pairs (`data/reference/`) once
per process and caches them. Four answers, never a guess:

- **listed in SIDER label data** — the pair is in SIDER's label-derived pairs.
- **not listed in SIDER label data** — with the standing note that SIDER covers
  ~1,300 drugs, so absence is unknown, not proof.
- **drug not in SIDER vocabulary — cannot judge** — e.g. DUPIXENT.
- **SIDER reference files are not installed** — when `data/reference/` is absent.

## Two scoped additions (and why)

The batch modules were built for a refresh stage, not a page:

| Addition | Why | Guard |
|---|---|---|
| `signal_repository.pair_single_event_counts` | `regime` needs the single-event share per quarter; the batch version fills it for spike candidates in one pass over many pairs | one pair, one query |
| `confounding.score_pair` | `probe_signals` builds per-drug temp tables for hundreds of pairs; for one page that setup dominates | the flagging rule moved into a shared `_judge`, and a parity test asserts `score_pair` returns identical enrichment/flag results to `probe_signals` on the same fixture rows |

No statistic was reimplemented: the term sets, enrichment definition,
thresholds and flag rule are the existing ones.

## Live results (eight-quarter database, 2,831,775 current cases)

| Pair | Headline | Measured |
|---|---|---|
| DAPAGLIFLOZIN / DEATH (`#1045040`, a = 3,117) | **Reporting artifact** | 608 cases in 2025q4 vs baseline median 28; 95% single-event (baseline 59%) |
| DEPO-PROVERA / MENINGIOMA (`#1060037`, a = 1,612) | **Reporting artifact** | 324 cases in 2025q4 vs baseline median 35; 97% single-event (baseline 61%) |
| DUPIXENT / CONDITION AGGRAVATED (`#1137692`, a = 11,013) | **Not an adverse-event term** | disease-flare term; treatment-failure enrichment 1.574× (27.8% of pair cases vs 17.7% of all DUPIXENT cases) |
| DUPIXENT / PRURITUS (`#1139326`) | Consistent across quarters | 8/8 quarters elevated; no burst, no ramp, label unknown (drug not in SIDER) |

### The DEPO-PROVERA/MENINGIOMA result differs from the README

The README case expects *"magnitude driven by reporting pattern"*. The page
says **reporting artifact**, and that is what the modules actually measure on
today's data:

```
quarter      a  drug   single  single-share  within-drug share
2024q1      0   123       0         0%             0.0%
2024q2      3   119       0         0%             2.5%
2024q3      2   145       1        50%             1.4%
2024q4     35   196      17        49%            17.9%
2025q1     36   212      26        72%            17.0%
2025q2    489   712     467        96%            68.7%
2025q3    723   986     713        99%            73.3%
2025q4    324   487     315        97%            66.5%
```

The within-drug share did ramp — 0% to 73% — but the latest quarter is 66.5%,
below the 2025q3 peak, and `regime.py` requires the share to still be peaking
to call a ramp. Even with the single-event counts zeroed (so the bulk rule
cannot fire) the ramp does **not** trigger on this series. Meanwhile 97% of the
latest quarter's cases are single-event reports, which is the bulk pattern.

`regime.py` deliberately makes the two flags mutually exclusive — a one-quarter
bulk artifact cannot also be a gradual ramp — and the brief's priority puts the
artifact first. So the disagreement is between the README's expectation and
the module's current thresholds, not between the page and the data. My reading
is that the module is right about the data and the README is describing the
2025q3 peak; if you would rather the ramp win when it ever fired, that is one
line of priority, but it would need the ramp's own "still ramping" rule
relaxed first, which is a statistics change I did not make.

## Performance (measured, this machine)

| Step | Cold | After cache |
|---|---|---|
| SIDER reference parse (once per process) | ~3 s | 0 |
| `pair_single_event_counts` (DUPIXENT, 30k pair cases) | ~4 s | 0 |
| `confounding.score_pair` (DUPIXENT, 212k drug cases) | ~10 s | 0 |
| Full signal page | 33 s | 13–17 s |

The page was already ~8 s before this change; the verdict layer adds ~20 s
cold and ~0 on a repeat view for the same pair. That is far from the brief's
p95 < 300 ms, and it is not fixable by indexing: the cost is scanning every
case of a blockbuster drug for the baseline co-event share. The brief's own
answer is the batch stage (compute per-signal verdicts on refresh, store them,
serve from the store) — that is the next step, not a tweak. The in-process
cache only helps within one process and one hour.

## Verification

| Check | Result |
|---|---|
| `pytest tests/unit/test_verdict_service.py tests/unit/test_signal_verdict_view.py tests/integration/test_confounding_probe.py tests/integration/test_signal_page.py -q` | 35 passed |
| Full suite | **exit 0, 618 tests, 0 failures** |
| `score_pair` vs `probe_signals` parity (5 seeded signals) | identical pair/drug counts, enrichments and flags |
| Live pages | the four pairs above render 200 with the verdicts in the table |
| Figures-drift contract | untouched (no change to `signal_scores`, no statistic thresholds altered) |

Unit tests cover every priority path (including that the artifact outranks a
confounded, consistent pair), the sentence wording for recent/insufficient
history, and all four label states with a missing reference. The suite runs
without the SIDER files: the reference is a parameter, not a hard import.

## What is not built (Phase 4 remainder)

1. **No persistence.** Verdicts are computed per request and cached in memory;
   nothing is stored, so a restart or a second worker recomputes. The brief's
   migration + `refresh_quarter.py` stage is the fix.
2. **No endpoints.** `GET /api/signals/<id>/verdict`, `/api/drugs/<name>/signals`
   (verdict-enriched), `/api/search` and `/api/stories` are untouched.
3. **No p95 target.** See the performance table; the batch stage is the lever.
4. **The signals list has no verdict column** — it still does not, by design,
   until verdicts are stored in bulk.

## Decisions for you

1. **DEPO-PROVERA/MENINGIOMA** — see above: artifact vs the README's
   reporting-pattern expectation. I did not change `regime.py`'s thresholds or
   its mutual exclusivity; that is a statistics call, and yours.
2. **Missing reference degrades to "cannot judge"**, not to "not listed". If
   you would rather the page hide the check entirely when SIDER is absent, say
   so — the state is already machine-readable.
3. **Page latency.** If the signal page must stay under a second before the
   batch stage exists, the honest interim is to compute only the cheap checks
   (burst, ramp, vocabulary) on request and defer confounding to the batch;
   that would drop the page back to roughly its pre-Phase-4 time at the cost of
   a "not computed yet" state for one check.
