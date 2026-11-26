# Runbook — put the real 8-quarter FAERS corpus into a hosted database

Audience: the operator who has a deployed PharmaSignal with an empty, migrated
database (see the README's `## Deployment`) and needs the 2024q1–2025q4 corpus
inside it. Nothing here is a code change: it is a sequence of one-off jobs run in
the same image with the CMD overridden, against the hosted database.

Two paths, in this order:

1. **Restore a dump**, if one exists. Cheap, exact, and the only way to get the
   *processed* state (signal scores, per-quarter margins, dossiers) without
   recomputing it.
2. **Download and ingest quarter by quarter**, if no dump is available. Slower
   but reproducible from the public FDA files, and the only path that works when
   the previous host is gone.

Either way, finish with §5 (verify) — a corpus that loaded but does not have the
dedup invariant or a matching `background_n` is not loaded.

---

## 0. What "loaded" looks like (measured, 2026-10-10 ingest)

The numbers a correct 8-quarter load reproduces. Use them as the checkpoint
oracle: if a run ends anywhere else, stop and read §6 before continuing.

| Metric | Measured value |
|---|---|
| Case rows loaded (all versions retained) | 3,236,977 |
| Distinct cases = current versions (`is_current`) | 2,831,775 |
| Superseded versions (kept, flagged stale) | 405,202 |
| Drug rows / event rows | 15,164,870 / 11,299,153 |
| Distinct normalized drugs / events | 98,689 / 18,607 |
| Rows rejected at parse (demo/drug/reac) | 0 / 0 / 0 |
| Orphan drug / event rows | 0 / 0 |

Per-quarter current-version counts (the per-quarter checkpoint's acceptance test):

| Quarter | Case rows | Current |
|---|---|---|
| 2024q1 | 406,184 | 338,828 |
| 2024q2 | 397,118 | 336,410 |
| 2024q3 | 405,513 | 347,678 |
| 2024q4 | 410,849 | 339,554 |
| 2025q1 | 400,514 | 333,349 |
| 2025q2 | 392,999 | 338,468 |
| 2025q3 | 438,512 | 412,200 |
| 2025q4 | 385,288 | 385,288 |

Downstream, for the same corpus: PRR screen over the full background
(`compute_signals.py --mode both --min-cases 3`) takes **610.8 s** (all suspect
drugs: 1,040,362 PRR-screened of 1,735,502 pairs ≥ 3 cases) and **150.4 s**
(primary-suspect mode: 204,801 of 403,757). SIDER 4.1 label recall on that screen
is 49.5% (PRR) / 61.8% (ROR).

Storage: plan for the raw archives as well as the database. The one measured
archive is **2024q1 at 67 MB**; the design estimate for eight extracted quarters
is **~1.5–2 GB** of raw text. Database size for the full corpus has not been
measured on this project — provision generously rather than tightly, and put
`FAERS_DATA_PATH` on a volume so the extracts survive a re-ingest.

---

## 1. Preconditions

```bash
# same image as the web service, with the hosted database URL
export DATABASE_URL='postgresql://...'      # direct/private endpoint (§4.3)
python scripts/migrate.py                    # schema, idempotent
python scripts/doctor.py                     # interpreter, config, migrations, gates
curl -fsS "http://<host>/readyz"             # {"status":"ready","database":"ok"}
```

- `data/processed` (or `PROCESSED_DATA_PATH`) writable: the quality and refresh
  reports are written there. The database also keeps its own copy in
  `data_quality_reports`, so a lost volume never loses a loaded quarter's stats.
- `FAERS_DATA_PATH` (default `data/raw/FAERS`) writable for path 2.
- Use the **direct** database endpoint, not a transaction-mode pooler (§4.3).
- Only **one** ingestion or refresh job at a time, anywhere (§4.2).

---

## 2. Path A — restore a dump first

### 2.1 Look for one

A dump is the fastest route and the only one that carries the processed state.
Look in this order:

1. `<repo>/backup/pharmasignal-*.dump` on the machine that built the corpus.
   `backup/` is gitignored, so it is **not** in the repository or the image — it
   only exists where ingestion was run.
2. The backup taken before migration 004 in
   [docs/migrations/004_focus_drug_brand_aliases/RUNBOOK.md](../migrations/004_focus_drug_brand_aliases/RUNBOOK.md) §1
   (`pg_dump --format=custom --no-owner`).
3. Any platform snapshot/backup of the old database (Railway, or whatever hosted
   it), restored to a scratch database and dumped from there with `pg_dump`.

There is **no corpus dump in this repository**, and `.pgdata/` is a live data
directory, not a portable artifact — never copy it between servers.

### 2.2 Validate before restoring

```bash
pg_restore --list backup/pharmasignal-<stamp>.dump | head -20   # archive is readable
pg_restore --list backup/pharmasignal-<stamp>.dump | grep -c 'TABLE DATA'  # non-zero
```

Check three things:

- **Format**: `--format=custom` archives restore with `pg_restore`; a plain-SQL
  `.sql` dump restores with `psql -v ON_ERROR_STOP=1 -f`. Do not mix the tools.
- **Schema vintage**: does it contain every migration you need? The cheap answer
  is to restore and then run `python scripts/migrate.py` — it is idempotent and
  records what it applies in `schema_migrations`. A dump from before
  `008_label_products` will simply get the missing ones.
- **Corpus size**: after restoring, `cases` should be ~3.2 M rows (§0). A dump
  with a few thousand rows is a fixture/dev database, not the corpus.

### 2.3 Restore

Measured on the 2026-10-16 full-size rehearsal (`pharmasignal_staging`,
PostgreSQL 14.17 client tools): **dump 58 s, 689 MB; restore ~87 min**. Plan the
window around the restore time, and note it is dominated by index builds, not by
the dump size.

```bash
# fresh database on the host (managed instances usually create it for you)
psql "$ADMIN_URL" -c 'CREATE DATABASE pharmasignal_restore;'

time pg_restore --no-owner --no-privileges --jobs=4 \
  --dbname="$DATABASE_URL" backup/pharmasignal-<stamp>.dump

python scripts/migrate.py          # apply anything the dump predates
```

`--no-owner --no-privileges` is required when the dump came from a role the host
does not have. Use `pg_restore` from a client at least as new as the server's
major version.

**The restore has no checkpoint.** It is one job: if it dies, `pg_restore` does
not resume, and a partially restored database is not a valid starting point —
drop and recreate the database, then run it again. This is the single biggest
difference from path B, where a killed client costs at most one quarter.

### 2.4 What a restored dump already has

| Table | Present in a full corpus dump? |
|---|---|
| `cases`, `case_drugs`, `case_events`, `outcomes` | yes |
| `signal_scores`, `signal_quarterly` | yes — the screen is already computed |
| `quarter_population`, per-quarter margins | yes (rebuilt at ingest) |
| `data_quality_reports`, `ingest_runs` | yes — the history of the original loads |
| `doc_chunks` (labels), `investigation_dossier_copies` | only if those jobs ran |
| `eval_questions`, `eval_results` | only if the evaluation was seeded |

So after a restore you can normally **skip** ingestion and `compute_signals.py`,
and go straight to §5. Re-run `compute_signals.py` only if you restored a dump
whose corpus no longer matches its `signal_scores` (e.g. you loaded extra
quarters) — check with the `background_n` query in §5.

---

## 3. Path B — download and ingest quarter by quarter

Run this from a machine or job container that has the image, the database URL,
and a volume for `FAERS_DATA_PATH`. It is CPU- and disk-heavy, not memory-heavy;
the loader streams each quarter into `UNLOGGED` staging tables.

### 3.1 Where the raw files live

```
$FAERS_DATA_PATH/                     default: <repo>/data/raw/FAERS
├── archives/
│   ├── ASCII-2024q1.zip              byte-for-byte download, never modified
│   └── ...
├── 2024q1/
│   ├── DEMO24Q1.txt                  the archive's own member names
│   ├── DRUG24Q1.txt
│   └── REAC24Q1.txt
└── ...
```

- Source: FDA FIS ASCII quarterly exports —
  `https://fis.fda.gov/content/Exports/faers_ascii_<quarter>.zip`, with
  `https://fis.fda.gov/content/Exports/ASCII-<quarter>.zip` as a fallback pattern.
- The downloader extracts only `DEMO`, `DRUG`, `REAC` by default, verifies the
  zip is a valid archive containing those prefixes before extracting, and writes
  through a `.zip.part` file so a truncated download never becomes data.
- Archives are **not** deleted after extraction; extraction is skipped when the
  expected files are already there. This is what makes re-ingest cheap.
- Raw files are gitignored. Keep them on a volume, and copy them to the new host
  if you have them — re-downloading 8 quarters is unnecessary work.
- `FAERS_DATA_PATH` must be the same path for the download and the ingest run,
  otherwise `run_ingestion.py` will look for `$FAERS_DATA_PATH/<quarter>/` and
  find nothing.

### 3.2 Download

```bash
python scripts/download_faers.py      # defaults to FAERS_QUARTERS (2024q1..2025q4)
python scripts/download_faers.py --quarters 2024q1,2024q2,2024q3,2024q4
python scripts/download_faers.py --force   # re-download + re-extract everything
```

Per-quarter, the downloader reports `downloaded` or `exists (skipped)` and keeps
going after a failure; the exit code is 1 if any quarter failed.

A `404` for the newest quarter is expected, not a bug: FAERS publishes roughly
two months after quarter close.

### 3.3 Ingest

One run for the whole set is the normal case — the dedup pass needs every
quarter at once anyway:

```bash
python scripts/run_ingestion.py \
  --quarters 2024q1,2024q2,2024q3,2024q4,2025q1,2025q2,2025q3,2025q4
```

Or, for control over the pace (and for a host whose statement timeout you are
still tuning), one quarter per invocation, oldest first:

```bash
for q in 2024q1 2024q2 2024q3 2024q4 2025q1 2025q2 2025q3 2025q4; do
  python scripts/run_ingestion.py --quarters "$q" || break
done
```

Both are safe: loading is idempotent (`cases ON CONFLICT (primaryid) DO NOTHING`,
same for drug and event rows), so a quarter already loaded is skipped and its
rows are reported as `skipped`, not duplicated.

**Measured time**: the only wall time on record is the single-quarter 2024q1 run,
**~101 s** (parse → load → dedup → report). Eight quarters were never timed as a
total, so treat ~101 s per quarter as the order of magnitude on a direct
connection and let the host's CPU and network decide the rest. Give the job a
generous timeout — it is a batch job, never a request.

#### Checkpoints: what a partial run leaves behind

`run_ingestion.py` checkpoints **per quarter**, and it checkpoints in the
database, not on disk:

1. On start it inserts one `ingest_runs` row (`status = 'running'`, the quarter
   list, `run_id`).
2. After each quarter commits — the loader opens one transaction per quarter with
   `COPY` into `UNLOGGED` staging tables, inserts into `cases` / `case_drugs` /
   `case_events`, drops the staging tables, commits — the partial quality report
   is (re)written: `DELETE FROM data_quality_reports WHERE run_id = …` then one
   `INSERT`, with `status: partial` and the quarters done so far. There is exactly
   one report row per run, updated in place.
3. On success the run is marked `succeeded` with `duration_seconds`, the quality
   report is written to `data/processed/`, and the report row becomes `complete`.
4. On any exception (including `KeyboardInterrupt`) the run is marked `failed`
   with `error`, after re-persisting whatever quarters completed. `SIGKILL` cannot
   do that, so it leaves a `running` row — see the lock below.

Consequence: **a killed client costs at most the quarter in flight.** Completed
quarters are committed and their stats are stored; the fix is to re-run the same
command, which skips the loaded quarters and continues. Do not delete rows to
"start clean".

`data_quality_reports.report` is a JSON snapshot of the parse/validation stage,
per quarter; `scripts/summarize_quality.py` rebuilds the consolidated summary
from the database, so nothing depends on the JSON files on disk (a `--fixtures`
test run would overwrite those).

#### Cross-quarter dedup and the margins

After all requested quarters load, in the same run:

- **Dedup**: reads the `DEMO` file of *every quarter present in the database*,
  not just this run's quarters, applies the version rule, and flags exactly one
  current version per `case_id` (older versions are retained, flagged stale —
  never deleted). If a DEMO file for an already-loaded quarter is missing
  locally, the run **fails** with the list of missing quarters rather than
  demoting cases it cannot see. `--skip-dedup` leaves `is_current` untouched
  (useful only when you know the flags are already right); `--dedup-only`
  recomputes the flags without loading anything. `--fixtures` is the one
  exception: the sample set covers 2024q1/q2 only, so any other quarter already
  in the database is decided from the rows it loaded (same `FDA_DT`/version
  markers), keeping the CI step reproducible on a dev database without
  `--skip-dedup`.
- **Margins**: `refresh_quarter_margins()` rebuilds `quarter_population` and the
  per-quarter drug/event margins from the current cases in the same transaction.
  These are what the signal pages count from, so a corpus whose margins are empty
  renders zero-case signals. If a run died between dedup and the margins,
  `python scripts/refresh_quarter_margins.py` rebuilds them alone.

### 3.4 Then compute the screen

```bash
python scripts/compute_signals.py --mode both --min-cases 3     # 610.8 s + 150.4 s
```

Optional follow-ups, only if you want the corresponding pages to have data:

```bash
python scripts/ingest_labels.py        # DailyMed SPL label chunks (network, per-drug)
python scripts/precompute_dossiers.py  # stored verification dossiers
python scripts/validate_concordance.py # needs the SIDER 4.1 reference files mounted
```

SIDER reference files are not in the repository or the image; without them every
label check reports `unknown` and the concordance stage is skipped, not failed.

---

## 4. The two behaviours that decide whether a job survives

### 4.1 Per-quarter checkpoint (repeated here because it is the recovery plan)

| Failure | State left behind | Recovery |
|---|---|---|
| Ctrl-C / exception | Current quarter rolled back; earlier quarters committed; run `failed` with error | Re-run the same command |
| `SIGKILL`, host restart, dropped connection | Current quarter rolled back; earlier quarters committed; run still `running` | Re-run: the next start marks it `failed` (orphan recovery) |
| Process killed between quarter commit and report write | Rows present, report row missing that quarter's stats | Re-run; rows are skipped as duplicates, stats are regenerated |
| Download interrupted | `.zip.part` remains, archive absent | Re-run the downloader |

Verification after any resume:

```sql
SELECT run_id, quarters, status, round(duration_seconds::numeric, 1) AS secs, error
FROM ingest_runs ORDER BY run_id DESC LIMIT 10;

SELECT source_quarter, count(*) AS case_rows,
       count(*) FILTER (WHERE is_current) AS current
FROM cases GROUP BY 1 ORDER BY 1;
```

Compare the second result to the §0 per-quarter table. `2024q1` must show
406,184 rows / 338,828 current, and the sum of `current` must be 2,831,775.

### 4.2 Single-writer lock

Ingestion takes a **session-level advisory lock**, id `8115201`, with
`pg_try_advisory_lock` before doing anything. It is not a queue: a second run
finds the lock held and exits with
`Another ingestion run is active (advisory lock held); refusing to start.`
`--dedup-only` takes the same lock.

What this means in practice:

- **One ingestion or refresh job per database, ever.** Two concurrent loads of
  different quarters would fight over `is_current` and the margins.
- **A dead client releases it automatically.** Session-level advisory locks die
  with their connection, so a crashed job never leaves the database wedged; the
  observable residue is a `running` row, recovered on the next start.
- **The orphan recovery is only safe because of the lock.** Any `running` row
  found *while holding* the lock is provably dead, which is why the next start can
  mark it `failed` without guessing.
- **Do not run this through a transaction-mode connection pooler.** A pooler that
  multiplexes sessions can hand the lock's connection to someone else or reset
  session state, defeating both the lock and the `UNLOGGED` staging tables. Use
  the direct endpoint for batch jobs; the pooler is for the web service.
- The lock does **not** cover `compute_signals.py` or the refresh API job; keep
  the batch sequence serial by hand (§3.4 after §3.3).

### 4.3 Host settings that will bite a long job

- **Statement timeout**: the loader's per-quarter transaction is a large
  `COPY`-then-`INSERT`; a platform-level `statement_timeout` of a few minutes
  will abort it. Check `SHOW statement_timeout;` on the direct connection and
  clear it for the batch session if the platform sets one.
- **Idle-in-transaction timeout**: not an issue for the loader (it is busy) but
  fatal for an interactive `psql` session left open during a restore.
- **Connection limits**: batch jobs need one connection; the web service has its
  own budget (`DB_POOL_MIN`/`DB_POOL_MAX`). Do not scale the web service to
  compensate for a slow corpus load.
- **Disk**: the raw extracts plus a database that will hold ~3.2 M cases and
  ~26 M child rows.

### 4.4 What the web tier does at this size

Every measurement before this one was taken on the 4,000-case fixture corpus.
To see what the first real load does to the worker, `signal_scores` was filled
with 2,000,000 synthetic pairs (1,000,000 of them screened, the runbook's
target), the migrations 001–005 indexes were in place, and the list and export
queries were timed:

| query | time |
| --- | --- |
| `/signals` count, screened set (1.0 M pairs) | 0.29 s |
| `/signals` page 1 (`ORDER BY a DESC LIMIT 25 OFFSET 0`) | 48 ms |
| `/signals` page 8,000 (`OFFSET 199,975`) | 1.8 s |
| `/signals` last page, read from the tail (`LIMIT 25`, ordering reversed) | 0.39 s |
| `/signals` last page, OFFSET-only (`OFFSET 993,309`) | 0.85 s |
| `/signals` page 1, sort by PRR (`COALESCE(prr, 0)`) | 0.72 s |
| `/signals` count, `drug ILIKE '%…%'` | 0.43 s |
| `/signals.csv` 10,000 rows (sort by `a`) | 0.12–0.20 s |
| `/signals.csv` 10,000 rows (sort by PRR) | 1.0 s |
| `/signals.csv` count | 0.24–0.44 s |
| footer corpus counts (on every `/signals` render) | 0.29 s |
| `SHOW statement_timeout` on the server | **0** — unbounded |

End to end against the same database through the Flask app: `/signals` 1.0–1.4 s
(1.1 s for page 1, 1.4 s for page 4,000), and `/signals.csv` 10,000 rows in
0.33–0.52 s, a 1.2 MB body. Before the tail read below, `/signals?page=40000` —
the pagination's Last link, on a 39,734-page list — answered `503` after 5.2 s;
it now answers 200 in 1.1 s, as do pages 39,990 and 39,999.

The shape of the problem is pages, not the export: `OFFSET` is scanned, so cost
grows with how far in the reader pages, and the name filters cannot use an
index. The export was already capped at 10,000 rows (`EXPORT_ROW_LIMIT` in
`app/api/__init__.py`, with the true total in `X-Export-Total`), so the file
itself is bounded at a few megabytes — but materialising it cost ~37 MB of
process memory per download (measured peak RSS), which four concurrent
downloads would multiply. It now streams from a server-side cursor in batches
(`iter_export_rows`, 500 rows at a time) and yields chunks, which brought that
to ~4 MB. What was unbounded was **time**. Two budgets now bound it
(`app/repositories/pool.py`):

- `DB_STATEMENT_TIMEOUT_MS` (default 60,000) is applied to every pooled web
  connection through libpq `options`. Keep it below gunicorn's `WEB_TIMEOUT`
  (90 s) so PostgreSQL cancels the statement first and the reader gets a 503,
  instead of gunicorn killing the worker mid-response and leaving a 502 and a
  reset connection.
- `DB_LIST_STATEMENT_TIMEOUT_MS` (default 5,000) is applied per transaction to
  the `/signals` and `/signals.csv` reads only. A filter that would scan for
  longer answers 503 with "narrow the filter"; the connection goes back to the
  pool with the session default intact.

**Paging to the end.** `list_signals` reads the last pages from the end of the
ordering: inside a window of `TAIL_READ_PAGES` (40) pages from the last one, it
asks for the rows in the reverse order with no OFFSET and turns them around, so
the final page of any size of list sorts 25 rows instead of the half-million
before it (`app/repositories/signal_repository.py`). The page number is clamped
to the last page before the rows are read, so `?page=999999` is also the last
page. A page in the *middle* of the list is still an OFFSET page unless the
Next link's `cursor` key says where it starts (see `docs/ux/03-pages.md`); a
page that overruns the 5 s budget answers 503 as it did before.

**The list's total.** The exact total of a filter set is counted once and cached
in the web process for a minute (`_COUNT_TTL_SECONDS` in
`app/services/signal_service.py`), so a walk through pages pays the count once
instead of once per page — on a 993,334-row screened view that is 0.32 s paid
per walk. `clear_profile_caches()` drops it, and after a corpus load either
wait the minute out or restart the web workers (each worker caches its own). A
page whose cached total is stale is counted again before it is rendered, so the
cache cannot leave a table blank.

If a deep page starts answering 503 on the real corpus, that is the budget
doing its job, not a bug: raise `DB_LIST_STATEMENT_TIMEOUT_MS` only together
with a measurement, and prefer narrowing the filter. Only pages outside the
tail window can do it; the Last link cannot.

---

## 5. Verify the load (either path)

Run all of these against the hosted database. Every number must match §0.

```sql
-- 1. row counts
SELECT (SELECT count(*) FROM cases)                                   AS case_rows,
       (SELECT count(*) FROM cases WHERE is_current)                  AS current_rows,
       (SELECT count(*) FROM case_drugs)                              AS drug_rows,
       (SELECT count(*) FROM case_events)                             AS event_rows,
       (SELECT count(DISTINCT drug_normalized) FROM case_drugs)       AS drugs,
       (SELECT count(DISTINCT event_term) FROM case_events)           AS events;

-- 2. dedup invariant: one current version per case, and no orphans
SELECT count(*) AS case_ids_with_two_current
FROM (SELECT case_id FROM cases WHERE is_current
      GROUP BY 1 HAVING count(*) > 1) t;                              -- 0
SELECT (SELECT count(*) FROM case_drugs  d
        LEFT JOIN cases c ON c.primaryid = d.primaryid WHERE c.primaryid IS NULL)
     + (SELECT count(*) FROM case_events e
        LEFT JOIN cases c ON c.primaryid = e.primaryid WHERE c.primaryid IS NULL)
                                                                      -- 0

-- 3. every loaded quarter, and the margins that drive the pages
SELECT * FROM quarter_population ORDER BY quarter;
SELECT count(*) AS loaded_quarters FROM quarter_population;           -- 8

-- 4. the screen covers exactly the current corpus (skip if you have not run it)
SELECT min(background_n) = max(background_n) AS uniform,
       min(background_n)                     AS n
FROM signal_scores WHERE period = 'all';     -- uniform = true, n = 2831775
```

Then the operator-facing checks:

```bash
python scripts/summarize_quality.py --quarters 2024q1,2024q2,2024q3,2024q4,2025q1,2025q2,2025q3,2025q4
python scripts/doctor.py
curl -fsS "http://<host>/readyz"
curl -fsS -o /dev/null -w '%{http_code}\n' "http://<host>/signals"
```

In the UI, `/` should lose its "No corpus loaded" badge and show
`FAERS 2024q1–2025q4 · 2,831,775 reports · 1,040,362 screened pairs`, with the
four case files back; `/data-quality` should show eight quarter rows and an
audit badge that is not "Audit Uninitialized". `/drugs/METFORMIN` and
`/events/DEATH` must answer 200, not 404.

---

## 6. Failure modes

| Symptom | Likely cause | Do this |
|---|---|---|
| Download `404` on the newest quarter | Export not published yet (~2-month lag) | Drop that quarter; load what exists |
| `Download failed … not a valid zip archive` | Truncated download, proxy interstitial | Re-run; the `.zip.part` is removed automatically |
| `Deduplication needs DEMO files for every loaded quarter; missing: …` | Raw extracts for an earlier quarter are not on this host | Copy them back, or download them (`--quarters <missing>`); do not use `--skip-dedup` to get past it |
| `Another ingestion run is active (advisory lock held)` | A job is genuinely running, or a pooler holds the session | Confirm with `SELECT * FROM pg_stat_activity WHERE query LIKE '%advisory%';` then wait; never kill a live load |
| `running` row older than the lock | Client died mid-run | Re-run ingestion; the next start marks it `failed` |
| Per-quarter counts lower than §0 | Quarter still loading, or the wrong database | Finish the run, then check `DATABASE_URL` with `SELECT current_database();` |
| `current` counts fine but pages say "no quarters loaded" | Margins never rebuilt | `python scripts/refresh_quarter_margins.py` |
| Signal page counts are zero with a healthy corpus | Screen not computed | `python scripts/compute_signals.py --mode both --min-cases 3` |
| `background_n` differs from the live current count | Scores computed before the last quarter landed | Recompute the screen; do not edit rows |
| Restore fails partway | `pg_restore` has no resume | Drop the database, recreate, restore again (§2.3) |
| Restore complains about roles/ownership | Dump came from another role | `--no-owner --no-privileges` |
| Statement timeout / connection reset during a quarter | Host `statement_timeout`, or a pooler in front | Use the direct endpoint, clear the timeout, retry the same command |

---

## 7. Do not

- Do not run two ingestion or refresh jobs at once, and do not "unlock" by
  cancelling a live session.
- Do not delete rows from `cases` to redo a quarter; loading is idempotent and
  the stale rows are part of the dedup model.
- Do not copy `.pgdata/` between machines — dump and restore instead.
- Do not treat a `--fixtures` ingest as the corpus; it writes a fixture report
  that can overwrite `data/processed` files (the database-backed summary is the
  one to trust).
- Do not put the corpus load inside a request, a healthcheck, or a deploy step.
