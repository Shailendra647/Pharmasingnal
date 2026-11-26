# Phase 3 — Pages (3.1 home, 3.2 drug profile)

Status: **3.1–3.4 complete** (home, drug profile, signal detail, signals list).
The rest of Phase 3 (stories, method, data audit, API docs) is not started. The other existing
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
  page rather than an empty table. The last 40 pages are read from the end of
  the ordering (`TAIL_READ_PAGES`: reversed order, no OFFSET, at most 1,000
  rows), so the final page sorts 25 rows rather than the half-million before
  it. A Next link also carries `cursor=v1.<a>.<signal_id>.<query digest>`, and
  the next page sorts from that key instead of sorting and discarding the rows
  before it. Measured on the 993,334-row screened view of the 2 M-pair corpus:
  the exact total is counted once per filter set and cached in the web process
  for a minute (`_COUNT_TTL_SECONDS`) — 0.32 s here, paid once per walk rather
  than per page, and the figure that would outgrow the 5 s budget first as the
  corpus grows. The last page then reads in 0.76 s against 1.54 s for a middle
  page (1.08 s and 1.86 s end to end with the count), and page 20,001 reads in
  0.82 s by key against 1.76 s by page number. A page that comes back empty off
  a cached total — a reload under the cache — is counted again and shown at the
  page the new number names, so the table is never blank. The total is always a
  counted number, never an estimate. That is a cheaper sort, not an index seek — the screened filter
  (`prr_screen OR ror_screen`) has no index that provides this order, so both
  reads scan the table, and what the key removes is the 496,650 rows sorted
  and thrown away. The page number remains the contract: the same URL without
  the cursor renders the same page the slow way, so bookmarks keep working, and
  a cursor minted for another query (another filter, sort or order) is ignored
  rather than obeyed. A key is offered only for the `a`/`case_count` orders,
  which sort a real column; `prr`/`ror`/`chi_square` sort an expression with
  nothing to leave out (0.65 s keyed against 0.62 s with the OFFSET), so they
  stay OFFSET pages under the same 5 s statement budget.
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

3.5 stories + `content/stories/*.md` · 3.6 method · 3.7 audit ledger ·
3.8 API docs · print stylesheet · the legacy `base.html`/`index.css` removal.

---

# Phase 3.3 — Signal detail (verdict first)

Status: **3.3 complete.** `/signals/<id>` is rebuilt on the design system. The
Phase 4 verdict layer is still absent; this page grades only what it can
measure and says so.

## What the page does, in the briefed order

1. **Breadcrumb and title** — Home / Signals / drug / reaction, with the pair as
   the page title and both names linking to their profiles.
2. **Verdict panel** — one headline verdict, one plain sentence of why, then a
   checklist of three checks, each with pass/review/insufficient glyph, its name
   and the measured value:
   - *Quarterly consistency* — from `app/statistics/qprofile.profile_verdict`,
     an existing hand-tested module; the count of evaluable quarters is printed.
   - *Screening rules* — PRR, ROR, Yates χ² and `a`, with which rule passed.
   - *Primary-suspect robustness* — the stored primary-suspect counterpart's
     PRR, or "no primary-suspect analysis stored" when there is none.

   The verdict is one of four: **Consistent across quarters**, **Mixed across
   quarters**, **Elevation is recent**, **Insufficient quarterly history** —
   the four kinds `qprofile` returns, mapped to the four badges. Three checks
   the brief lists (submission burst, notoriety ramp, confounding) plus label
   status are named on the page as *not scored yet*, because their verdict
   layer is Phase 4 and inventing them here would be fake precision.
3. **"What this number means"** — the PRR in a sentence, the four 2×2 cells
   spelled out in words, and the standing caveat that this compares reporting
   patterns and is not risk.
4. **Evidence** — a dot-and-whisker forest of PRR and ROR, all-suspect and
   primary-suspect, on one log axis with reference lines at 1 and 2; and a
   two-panel quarterly chart (case bars above, the pair's quarterly PRR below)
   sharing one x axis, hollow marks below the 3-case floor, the pooled PRR as a
   dashed rule, quarters labelled once.
5. **Arithmetic and screening** — the 2×2 table with row and column totals, the
   PRR calculation written out with the actual numbers (it is computed in the
   template from a/b/c/d, so the printed ratio cannot drift from the cells),
   the confidence intervals, the continuity-correction flag and each screening
   result.
6. **Co-reported reactions** — top 10 other terms in the pair's cases, with the
   share of pair cases; empty state explains that a missing list is a fact about
   the records.
7. **Cite, share, download** — drug and reaction links, `/api/signals/<id>`,
   an absolute permalink, a copy-citation button, and a citation block stamped
   with the FAERS range, refresh date and corpus N.

## Data and code

| Piece | Where |
|---|---|
| `get_pair_quarterly` | one query: co-occurrence `a`, drug cases, event cases and background N per quarter, from `signal_quarterly` plus live current-case counts |
| `get_co_events` | top other `case_events` terms within the pair's cases |
| `get_signal_page` | composes detail + series (quarterly PRR via `qprofile.quarter_prr`) + verdict + checks + forest rows + co-event shares |
| `_verdict_view`, `_signal_checks`, `_forest_rows` | pure functions, unit-tested without a database |
| `DS.chart.quarterly` | the two-panel chart; `miniForest` already existed |
| `number2` filter | grouped two-decimal figures, so χ² prints `5,437.80` not `5437.8` (the Phase 1 formatting contract) |

The old `signal_detail.html` remains on disk, unrendered, and is not touched in
this phase — its worktree edits are someone else's pending change.

## Verification

| Check | Result |
|---|---|
| `pytest tests/unit/test_signal_verdict_view.py tests/integration/test_signal_page.py -q` | **23 passed** (11 unit, 12 integration) |
| Full suite | **exit 0, 596 passed**, no failures |
| Live corpus, signal `#1139326` (DUPIXENT/PRURITUS) | 200; verdict "Consistent across quarters"; checks pass/pass/pass; arithmetic `[30672/212423] / [42094/2619352] = 8.9849`, matching the stored PRR |
| Live corpus, an unscreened pair | 200; verdict "Mixed across quarters", screening check marked review |
| Unknown id | 404 |
| Legacy chrome / remote assets | none (the permalink is deliberately absolute and same-origin) |

The integration tests seed one synthetic pair with known a/b/c/d, four quarters
and three extra reactions, then assert the printed sentence, every 2×2 cell,
the written-out formula, the co-event shares, and that an adequately exposed but
sparse pair is graded *insufficient* rather than guessed.

## What I could not verify

**No browser pass.** The forest, the two-panel quarterly chart, the verdict
panel's spacing and the copy-citation button have not been looked at. The charts'
geometry is computed from the data, but whether the stacked panels read well at
phone width is unverified.

## Decisions for you

1. **Three of the six briefed checks are not scored.** I will not print a
   verdict for submission-burst, notoriety or confounding before Phase 4 wires
   `regime.py` and `confounding.py` in. The page states this plainly instead of
   showing empty glyphs.
2. **"Insufficient" uses the amber check mark**, because the component set has
   pass/review/fail only. If insufficient should read as neutral grey, that is a
   one-line CSS addition.
3. **The quarterly PRR needs a 10-case drug exposure floor** (qprofile's own
   threshold). On small-corpus pairs everything grades insufficient — correct,
   but worth knowing before judging the page on fixture data.

---

# Phase 3.4 — Signals list (dense, filterable, exportable)

Status: **3.4 complete.** `/signals` is rebuilt on the design system, and the
filtered view now has an address and a file.

## What the page does

1. **One table, one filter set.** Drug, reaction, mode (all suspect vs
   primary-suspect), screened-only, case floor, sort column and direction. Every
   one of them lives in the query string, so a filtered view can be reloaded,
   bookmarked and sent to a colleague. The page opens on screened pairs —
   the list's whole point — with the checkbox visible and labelled, not a hidden
   default.
2. **Sortable headers that report themselves.** Each header links to the same
   filters with `sort_by` flipped; the active header carries `aria-sort`, and
   the `<caption>` reads out the current column and direction for anyone who
   cannot see the arrow.
3. **Density with the numbers intact.** Drug, reaction, cases, PRR with its 95%
   interval, ROR, Yates χ², and quarters at or above the 3-case floor as
   `screened/observed`. No chart cell, no badge, no verdict column: the verdict
   layer does not exist until Phase 4, and a column of no verdicts would be
   decoration pretending to be data.
4. **Keyboard access.** A skip link, then tab order through the form: text
   fields, selects, checkbox, Apply, CSV, then the table's row links. Header
   links are real anchors, so they are reachable and activatable without
   pointing. No JavaScript is involved in filtering, sorting or paging.
5. **Empty state** names the combination that matched nothing and offers the
   reset, rather than a bare zero.
6. **CSV export** of exactly the current filters *and* the current sort, as an
   attachment named `pharmasignal-signals.csv`. Capped at 10,000 rows; the link
   says so, and the response reports both rows sent (`X-Export-Rows`) and the
   untruncated total (`X-Export-Total`), so a truncated file can never look
   complete. Rows are streamed from a server-side cursor in batches and written
   out as chunks, so the export costs one batch of memory rather than the whole
   capped file; the count is taken before the first byte, so a filter too broad
   for its 5 s statement budget answers `503` instead of a half-written file.

## Data and code

| Piece | Where |
|---|---|
| `_signal_where` | the list's filter semantics in one place, used by the page count, the page query and the export |
| `SIGNAL_SORTS` | one sort map for the list and the export, so a column cannot sort two ways |
| `EXPORT_COLUMNS` | the CSV column order, defined next to the query that fills it |
| `_list_page_query` / `TAIL_READ_PAGES` | one page's SQL, and how far back from the end of the list it is read without an OFFSET |
| `export_signals` | filtered rows plus the untruncated total, capped by `limit` |
| `count_export_rows` / `iter_export_rows` | the export's count and its batched rows, behind the streaming route |
| `_signal_filters_from_args` | parses `request.args` once for both routes |
| `/signals.csv` | the export route; same parsing, same cap, same headers |

`corpus_facts` gained `screened_pairs_either` because the list's "screened"
means PRR ≥ 2 **or** ROR > 1, while the footer's colophon counts PRR-screened
pairs only (`prr_screen`). Both numbers are real: 1,148,975 pairs pass either
rule, 1,040,362 pass PRR. The page's standfirst now quotes the one its filter
actually uses, and says which rule it means; the colophon is unchanged.

`list_signals`'s body was refactored onto the shared helper. Its SQL, ordering,
pagination and response shape are unchanged — the existing list/search tests and
the API contract pass untouched.

## Verification

| Check | Result |
|---|---|
| `pytest tests/integration/test_signals_list.py -q` | **13 passed** |
| Full suite | **exit 0, 609 tests collected, 0 failures** |
| Live corpus, default view | 200; 1–25 of 1,148,975; page 1 of 45,959; `aria-sort="descending"` on Cases; Previous/Next disabled at the edges |
| Live corpus, `?drug=DUPIXENT&mode=primary_suspect&min_cases=50&sort_by=prr&order=asc` | 200; 1–25 of 223; every header, page and CSV link keeps `drug`, `mode`, `min_cases`, `sort_by` |
| `GET /signals.csv?drug=DUPIXENT&min_cases=50` | 200, `text/csv`, attachment; 228 rows = `X-Export-Rows` = `X-Export-Total`; header = `EXPORT_COLUMNS`; first row `1139326, DUPIXENT, PRURITUS, all, all, 30672` |
| Export sorted `prr asc` | rows come back ascending, i.e. the file matches the view's order |
| Export cap | `export_signals(limit=1)` returns 1 row and the true total |
| Unknown drug | 200 with the empty state; `/signals.csv` returns a header-only file |
| Pagination to the end (120 seeded rows, 5 pages) | every page equals its slice of one ORDER BY; `?page=999999` lands on page 5; the Last link and its target agree |
| 2 M-pair corpus, `/signals?page=40000` (last of 39,734) | 200 in 1.1 s, was `503` after 5.2 s; the tail query is `LIMIT 25` with no OFFSET |
| Legacy chrome / remote assets | none |

The tests seed one drug with four pairs — one PRR-screened, one ROR-only
screened, one unscreened, and one primary-suspect duplicate — so "screened"
means either rule, the mode toggle changes the rows, and the case floor is a
floor. The CSV test compares exported figures against the same rows read back
from the database, so a formatting change cannot pass silently.

## What I could not verify

**No browser pass.** The table's density at phone width, the filter row's wrap
behaviour and the sticky-header feel are unverified; I checked markup, status
codes and data, not pixels. Sorting was checked server-side (the rendered first
row and the `aria-sort` value), not by clicking.

## Decisions for you

1. **No period filter.** `signal_scores.period` holds only `'all'`, so a period
   control would offer one choice. Per-quarter counts exist in `signal_quarterly`
   and are already on the signal page; a real period filter needs rows per
   period first.
2. **Default is screened-only.** With the box unchecked the list is the full
   1,735,502 all-suspect pairs, which is a data browser rather than a signal
   list. If you would rather that be the default, it is one line.
3. **Export caps at 10,000 rows, ordered like the view.** Raising it is a
   constant; streaming unbounded millions from a request thread is the thing to
   avoid.
4. **The verdict column is absent, not empty** — it belongs with Phase 4.
