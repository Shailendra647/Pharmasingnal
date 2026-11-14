# Phase 3 — Pages (3.1 home, 3.2 drug profile)

Status: **3.1 and 3.2 complete.** The rest of Phase 3 (signal detail, signals
list, stories, method, data audit, API docs) is not started. The other existing
pages still render on the legacy `index.css` shell, untouched.

Date: 2026-11-14 · Branch: `ux-redesign`

## Scope this turn

Your instruction was to begin with the home page and the drug page. Those two
now use the Phase 2 design system, and they needed a shared shell to do it. No
other page changed appearance.

## What was built

### Shared shell — `app/templates/ds_base.html`

- Skip link as the first tab stop, serif wordmark, nav: **Search · Signals ·
  Data audit · API**.
- Footer colophon, from the database on every request:
  `Data FAERS 2024q1–2025q4 · refreshed 10 October 2026 · N = 2,831,775 reports
  · 1,040,362 screened pairs`, then one plain sentence that no figure here is an
  incidence or a causal claim.
- The decorative "Online" pill and the coloured `SCIENTIFIC NOTICE` banner are
  gone; the scientific caveat survives as plain prose in the footer.

`Stories` and `Method` are **not** in the nav: those pages are 3.5 and 3.6 and I
would rather ship no link than a dead one.

### 3.1 Home — `app/templates/home.html`

- Editorial hero: the question, one plain paragraph, and the live corpus facts
  as an eyebrow (`FAERS 2024q1–2025q4 · 2,831,775 reports · 1,040,362 screened
  pairs`).
- One search box with **Drug / Reaction** modes, backed by the existing
  `/api/search/drugs` and `/api/search/events` vocabulary endpoints. Arrow keys
  move, Enter opens, Escape closes; without JavaScript the form still submits
  to the signals list. Four example links beneath it.
- **Four case files**: DAPAGLIFLOZIN/DEATH (artifact), DEPO-PROVERA/MENINGIOMA
  (review), DUPIXENT/CONDITION AGGRAVATED (review), ORGOVYX/FATIGUE (consistent),
  each with a verdict badge and one paragraph of what the checks found. Every
  figure in that copy is quoted from `data/processed/signal_investigation_*.json`
  (see "Decisions" below).
- "How to read this" in one paragraph.
- **Removed:** the stat-tile wall, the focus-drug cards, the "Prominent Adverse
  Event Signals" PRR leaderboard, `online` status pill, gradient chrome.

### 3.2 Drug profile — `app/templates/drug.html`

- Header: report count as a suspect drug, primary-suspect count, screened
  reaction count, plus the quarter range and screening rules as a meta line.
- **Quarterly volume chart** (bars, labelled axes, text summary): volume bursts
  are visible before any statistic is read, which is the lesson of the
  dapagliflozin case file.
- **Screened reactions table**: reaction · cases · PRR with 95% CI as a
  log-axis dot-and-whisker (reference lines at 1 and 2) · Yates χ² · per-quarter
  case sparkline · quarters at the ≥3-case floor (`6/8`).
- **Server-side filtering and sorting, all in the URL**: `sort`
  (`a`/`prr`/`chi_square`/`event`), `order`, `min_cases`, `page`, and
  `admin=1` for utilization terms. Sortable headers carry `aria-sort`; a click
  reverses the order. Every link is shareable.
- **Utilization terms hidden by default** — `OFF LABEL USE`, `DRUG
  INEFFECTIVE`, `PRODUCT USE IN UNAPPROVED INDICATION` and the other entries of
  `NON_ADVERSE_EVENT_TERMS`. The toggle sits beside a plain explanation of why.
- **Pagination** with prev/last/next and a clamp: `?page=99` lands on the last
  page rather than an empty table.
- **Empty state** names the next action (lower the case floor / reset) instead
  of showing zeros.

### Data layer

| Function | Where | What it does |
|---|---|---|
| `corpus_facts(conn)` | `app/repositories/signal_repository.py` | One query: current case count, quarter list, last successful ingest time, pair totals, screened totals. Never the frozen ingest snapshot. |
| `list_drug_reactions(...)` | same | One page of a drug's screened pairs, filtered and sorted in SQL, plus their `signal_quarterly` counts zero-filled across the corpus quarters. |
| `admin_terms()` | same | Sorted `NON_ADVERSE_EVENT_TERMS` from `app/statistics/confounding.py` — one definition of "not an adverse event", not a second list. |
| `get_corpus_facts()`, `get_drug_reactions()` | `app/services/signal_service.py` | Argument sanitising (sort whitelist, order, integer clamps), page clamping, connection handling. |

The old `get_drug_profile` is unchanged and still serves the API; the page uses
it only for the header counts and the volume series.

### Front-end assets

`app/static/css/pages.css` (frame, hero, search, case files, filter bar,
pagination — tokens only), `app/static/js/ds-pages.js` (volume bars, row CIs and
sparklines from `data-*` JSON), `app/static/js/ds-search.js` (the combobox),
`miniForest` added to `ds-charts.js`.

## Verification

| Check | Result |
|---|---|
| `pytest tests/integration/test_pages_home_drug.py -q` | **12 passed** |
| `.venv/bin/python -m pytest -q` (full suite) | **exit 0, 573 passed**, no failures |
| `node --check` on `ds-charts.js`, `ds-pages.js`, `ds-search.js` | all parse |
| Live render, real corpus | `/` 200; `/drugs/DUPIXENT` 200 (302 rows, 13 pages); `?sort=prr&order=asc&min_cases=50`, `?admin=1&page=2` 200; `/drugs/NOTADRUG` 404 |
| Numbers cross-checked against SQL | header report/PS counts, corpus N, quarter range, refresh date, and every table row's cases/PRR/CI come from `signal_scores`; the tests read the same rows directly |
| Legacy markers in the new pages | 0 occurrences of `glass-card`, `stats-grid`, `data-table`, `badge badge-`, `SCIENTIFIC NOTICE`, `pulse-dot` |
| Remote requests in either page | none |

Tests seed one synthetic drug (`ZZTESTDRUG`) with known rows and delete it
afterwards, so filtering, sorting, the utilization toggle, min-cases and the
pagination clamp are all asserted against known values rather than whatever the
fixture corpus happens to contain.

## What I could not verify

- **No browser pass.** I have not looked at either page rendered. Spacing,
  the hero's line breaks, chart proportions, dark mode and the combobox's
  behaviour were reasoned from CSS/markup and tested structurally, not seen. The
  drug page in particular stacks a lot into a table row; it deserves a look at
  desktop and phone widths before the next phase builds on it.
- No keyboard or screen-reader session; the combobox keys and `aria-sort`
  semantics are implemented and untested in a real browser.
- No mobile viewport check. `pages.css` has one breakpoint for the case files
  and one for the volume block; the table relies on `.ds-table-wrap` to scroll.
- No performance measurement of the drug page on a heavy drug beyond ad-hoc
  runs (the profile query remains the old full-scan one).

## Decisions that need your eye

1. **Home case-file figures are quoted, not live.** The four teasers carry
   numbers from the investigation JSONs (e.g. "97% and 95% single-event reports",
   "17.9% to 73.3% within-drug share"). They will not move if the corpus is
   refreshed. Phase 3.5 renders stories from those same files, where a
   "numbers as of" stamp belongs; if you want the home teasers live before then,
   say so and I will drive them from the same queries.
2. **No verdict or label-status column on the drug table.** The brief's 3.2
   asks for both, but verdicts are Phase 4's backend and label/SIDER status has
   no table yet. Rather than a placeholder column I used "quarters at ≥3 cases",
   which comes straight from `signal_scores` and says something real about
   persistence. This is the biggest deliberate gap in 3.2.
3. **The `/dashboard` page still exists** (unchanged, unlinked, legacy CSS) so
   the Phase 1 dashboard regression keeps a target; it disappears when 3.4/3.6
   rebuild the remaining pages. One Phase 1 test now fetches `/dashboard`
   instead of `/` for that reason.
4. **`/drugs/<path:drug>` conversion is not in my commits.** The route in the
   committed tree is still `<drug>`; the slashed-drug converter in your working
   tree is your pending change and I staged around it. Slashed drug names will
   therefore 404 on the rebuilt page until that change lands.
5. **The card-like courtesies are gone on purpose**: no stat tiles, no icons,
   no coloured banner. If the home page feels too bare, the fix is more writing,
   not more chrome.

## Not done

3.3 signal detail · 3.4 signals list · 3.5 stories + `content/stories/*.md` ·
3.6 method · 3.7 audit ledger · 3.8 API docs · print stylesheet · the legacy
`base.html`/`index.css` removal.
