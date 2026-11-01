# 00 — Reconnaissance (Phase 0, read-only)

Recorded 2026-11-02 from the running repository, not from memory. Everything below was
verified by reading the source or running a command; the command is noted where it matters.

## 0.1 Stack (verified from source)

| Layer | Actual | Evidence |
|---|---|---|
| Backend | Flask 3.1.0, application factory `create_app()` | `app/api/__init__.py:256`; `requirements.txt` |
| Routing | Two blueprints: `api_bp` (`/api`), `pages_bp` (no prefix) | `app/api/__init__.py:26-27` |
| Templates | 7 Jinja templates: `base`, `dashboard`, `signals`, `signal_detail`, `drug_detail`, `event_detail`, `data_quality` | `app/templates/` |
| Frontend JS | One hand-written file, vanilla JS: autocomplete, SVG line chart, bar distributions | `app/static/js/app.js` (205 lines) |
| Styling | One stylesheet, `app/static/css/index.css` (691 lines), dark theme, CSS custom properties | — |
| Build toolchain | **None** (no package.json, no bundler, no node_modules) | repo root listing |
| JS framework | **None** | — |
| Charting library | **None** — hand-rolled SVG (`renderSvgLineChart`, `initDemographicCharts`) | `app/static/js/app.js` |
| DB driver | psycopg2 (binary 2.9.10), one connection per request via repository `connect()` | `app/repositories/*.py` |
| Tests | pytest 8.3.4; 497 tests (unit + integration), all passing | `.venv/bin/python -m pytest -q` → `497 passed`, exit 0 |
| CI | 5 workflows: `tests` (full suite), `evaluation`, `figures-drift`, `figures-drift-alert`, `migration-004` | `.github/workflows/` |

**External network dependency (Phase 2 must remove):** `app/static/css/index.css:6` does
`@import url('https://fonts.googleapis.com/css2?family=Inter…Outfit…JetBrains+Mono…')`.
Every page load hits Google Fonts (confirmed in the browser network log). No CDN scripts.

## 0.1b Health checks (Phase 0.2)

```
python -m app.bootstrap --check   → rc=0, "pinned deps: complete"
python scripts/doctor.py          → 9 PASS / 1 WARN / 0 FAIL (WARN = LLM/EMBEDDING keys unset)
pytest                            → 497 passed, exit 0 (no failures, no skips)
```

## 0.3 Routes (from source, each one curl-verified against the running app)

Server start command: `PORT=5000 .venv/bin/python scripts/run_api.py` → `http://127.0.0.1:5000`

### API (`app/api/__init__.py`, blueprint `/api`)

| Route | Returns (shape) | Verified |
|---|---|---|
| `GET /api/health` | `{status, service, database:{ok,error}, server_time, last_ingest:{run_id,status,quarters,…}}` | 200, 0.03 s |
| `GET /api/data-quality` | `{status, report_id, run_id, generated_at, quarters, report_status, stage_totals, database_counts, per_quarter, report}` | 200 |
| `GET /api/dashboard/stats` | `{cases_count, distinct_drugs, distinct_events, signal totals, focus_drugs[], top_signals[]}` | 200, 5.9 s (cold) |
| `GET /api/signals` | `{items[], filters{}, page, page_size, total}` | 200, 0.30 s |
| `GET /api/signals/<id>` | signal detail: 2×2 cells, PRR/ROR + CIs, chi_square, quarterly_history, sensitivity_counterpart | 200 |
| `GET /api/drugs/<name>` | drug profile: total_cases, roles, sex/age distribution, quarterly_trend, top_signals | 200, 0.003 s (cached) |
| `GET /api/events/<name>` | event profile (same shape) | 200, 2.4 s |
| `GET /api/focus-drugs` | focus-drug snapshot list | 200 |
| `GET /api/search/drugs?q=` | `{items:[{drug, max_cases, signal_count}]}` | 200, 1.3 s |
| `GET /api/search/events?q=` | `{items:[{event, max_cases, signal_count}]}` | 200, 1.0 s |
| `POST/GET /api/admin/refresh[/<id>]` | guarded by `ADMIN_API_KEY`; disabled → **503** (key unset in .env) | 503 as designed |

### Pages (`pages_bp`)

| Route | Template | Notes |
|---|---|---|
| `/` | redirect → `/dashboard` | |
| `/dashboard` | `dashboard.html` | stat tiles + focus cards + top-10 leaderboard |
| `/signals` | `signals.html` | filter form + 25-row table, autocomplete inputs |
| `/signals/<int>` | `signal_detail.html` | 2×2 matrix, PRR/ROR cards, sensitivity, quarterly chart, verification panel |
| `/drugs/<name>` | `drug_detail.html` | profile + top signals table |
| `/events/<name>` | `event_detail.html` | same |
| `/data-quality` | `data_quality.html` | **broken keys — Phase 1.3** |
| 404/500 | JSON under `/api/*`, HTML otherwise | `app/api/__init__.py:243-254` |

### JSON keys the frontend JS actually reads (`app/static/js/app.js`)

- `data.items[].drug` / `.event` / `.max_cases` (autocomplete dropdowns)
- `data.points[]` from `data-points` attribute (quarterly trend SVG: `a|cases|reports`, `quarter`)
- `data-distribution[]` attribute: `age_group` | `sex` | `role`, `cases`

Everything else is server-rendered Jinja context (`stats`, `signals`, `signal`, `profile`, `report`).

### Backend modules with **no UI surface** (confirmed: no route references them)

| Module | Purpose | Where its output goes |
|---|---|---|
| `app/statistics/regime.py` | bulk_single_event / notoriety_ramp flags | see 0.4 — **nowhere persisted** |
| `app/statistics/qprofile.py` | quarterly-PRR elevation verdict | see 0.4 — **nowhere persisted** |
| `app/statistics/confounding.py` | indication/treatment-failure enrichment | TEMP tables during run → JSON file (manual run) |
| `scripts/validate_concordance.py` | SIDER concordance | `data/processed/concordance_validation_latest.json` |
| `scripts/refresh_quarter.py` | 7-stage orchestrator | `refresh_jobs.report` (table empty) + `quarterly_refresh_latest.json` (**missing**) |
| `app/evaluation/*` + `scripts/run_evaluation.py` | evidence-gate evaluation | `eval_questions`/`eval_results` (4 rows) + CLI |
| `app/agents/investigation.py`, `app/verification/*` | investigation workflow + claim verification | CLI only (`scripts/run_investigation.py`) |

## 0.4 Where verdict inputs are persisted (decides Phase 4 design)

**Answer: they are not — not in the database.**

- Live DB has **15 tables**; there is **no** regime/qprofile/confound table:
  `case_drugs, case_events, cases, data_quality_reports, doc_chunks, eval_questions,
  eval_results, ingest_runs, outcomes, refresh_jobs, schema_migrations, signal_quarterly,
  signal_quarterly_q1only, signal_scores, signal_scores_q1only`
  (confirmed via `pg_tables` query; `grep regime|qprofile|confound migrations/*.sql` → 0 hits).
- `app/statistics/confounding.py:187-195` creates **`CREATE TEMP TABLE probe_pairs`** — session-scoped, gone after the run. The script writes `data/processed/confounding_probe_latest.json` (exists: 2026-10-16, `signals` = 200 sampled pairs, `flagged` = 129) — a *sampled probe*, not a per-signal store for all 1.04 M screened pairs.
- `scripts/refresh_quarter.py` stages 5–7 write `report["stages"]["regimes"|"profiles"|"confounding"]`
  into the refresh report JSON. **`data/processed/quarterly_refresh_latest.json` does not exist**
  and the `refresh_jobs` table is **empty** (0 rows) — no refresh report survives on this machine.
- `data/processed/` has 9 non-quality JSONs: `concordance_validation_latest`,
  `confounding_probe_latest`, `refresh_job_{1,3,4,6}.json`, `screening_comparison_8q_vs_q1.json`,
  `signal_investigation_next_tier.json`, `signal_investigation_orgovyx_dupixent.json`.

**Consequence for Phase 4:** per-signal verdict inputs must be *recomputed* (lazy) or *newly
persisted*. The brief's plan — additive table + batch builder in `refresh_quarter.py` + lazy
compute with cache on the detail page — is required, not optional. Label status needs SIDER
files under `data/reference/` (checked at Phase 4 time; `degrade gracefully` path must exist).

## 0.5 Design layer (where colours/fonts/spacing live)

- **Tokens:** `app/static/css/index.css:10-53` `:root` block — `--bg-primary: #070a13`,
  `--bg-secondary: #0d1222`, accents `--cyan-500 #06b6d4`, `--violet-500 #8b5cf6`,
  `--emerald-500`, `--amber-500`, `--rose-500`; text `--text-primary #f8fafc`;
  fonts `--font-sans: Inter`, `--font-display: Outfit`, `--font-mono: JetBrains Mono`;
  radii `6/10/16/24px`; `--glow-cyan`, `--glow-violet` shadow tokens.
- **Fonts are external:** `index.css:6` Google Fonts `@import` (Inter + Outfit + JetBrains Mono).
- **Chrome:** `app/templates/base.html` — header/nav, `SCIENTIFIC NOTICE` banner, footer,
  decorative `Online` status pill (`base.html:45-49`).
- **Layout:** heavy use of **inline `style=` attributes** inside templates (e.g. every stat card
  in `data_quality.html`, `signal_detail.html`) — a Phase 2 constraint: tokens alone do not
  currently drive the pages; inline styles must be removed for the design system to take hold.
- **Component classes:** `.glass-card`, `.stat-card`, `.data-table`, `.badge*`,
  `.contingency-grid`/`.c-cell`, `.autocomplete-*`.

## Brief vs. code — disagreements (code wins, as instructed)

1. **"doc_chunks = 0 / RAG not built"** — the *live database* has **699 `doc_chunks` rows across
   15 drugs** (DailyMed SPL ingestion ran; `tests/integration/test_label_ingestion.py` covers it).
   The *stored quality report* says 0 because it was snapshotted at ingest time before label
   ingestion. `app/rag/`, `app/verification/`, `app/agents/` exist and are tested (497 green).
   What is genuinely absent: any **UI** for them, and any **LLM/embedding provider** call.
2. **"make run_ingestion always run the global dedup pass regardless of --quarters"** —
   already implemented: `run_ingestion._loaded_quarter_dirs()` reads every quarter present in
   `cases` and refuses to run with missing DEMO files; `tests/integration/test_ingestion.py::
   test_partial_run_does_not_demote_other_quarters` already ingests A+B then re-ingests A alone
   and asserts the invariant (lines 89-134).
3. **"run #10 re-flagged is_current only within its quarters"** — disproven; see `01-data-truth.md` §1.1:
   the invariant currently **holds** (0 case_ids with 0 or >1 current rows).

## Running services (for later phases)

| Process | Command | Status |
|---|---|---|
| PostgreSQL | local (Homebrew), port 5432 | running; dev + test DBs, 4/4 migrations |
| Flask dev server | `PORT=5000 .venv/bin/python scripts/run_api.py` | running (started for this recon; Werkzeug dev server, `Debug mode: off`) |

No other services were started, stopped or modified. No files outside `docs/ux/` were written.