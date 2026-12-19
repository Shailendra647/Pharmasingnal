# PharmaSignal

**Detect signals. Retrieve evidence. Verify claims.**

PharmaSignal is an evidence-verified adverse-event signal intelligence prototype built on public FAERS data and FDA documentation. It processes multi-quarter FAERS data, computes full-background disproportionality statistics (PRR/ROR), analyzes quarterly trends, retrieves FDA label evidence via section-aware RAG, and runs a tool-using agentic investigation workflow whose claims are **independently verified** before display.

> **Status:** Phases 1–4 implemented — data foundation, statistical engine, evidence pages (drug, reaction, signal, changes), and the verified investigation workflow (dossiers, label RAG, claim checks). See `docs/plans/` for the full plan.
>
> **Live demo:** (placeholder) `https://<railway-domain>` — public URL to be added after deploy. The hosted demo runs on the 2025Q4 quarter only; the results above describe the full 8-quarter run.

## Scientific position

Decision-support prototype based on public spontaneous-reporting data. **Not** a clinical decision-support, diagnostic, treatment-recommendation, causality-assessment, or medical-advice system. FAERS disproportionality results are **screening hypotheses, not proof of causation**. Signal ≠ causation, ≠ incidence, ≠ risk probability.

## Architecture (target)

```
Web UI → Flask API → Signal Service / RAG Service / LangGraph Agent
                        ↓                ↓              ↓
              PostgreSQL (FAERS, signals) pgvector   Tools (SQL/Signal/Trend/RAG)
                        ↑                             ↓
              FAERS pipeline                  Verification engine
                                        (numeric / citation / causal-language)
```

## Tech stack

- **Language:** Python 3.12
- **Web framework:** Flask 3.1 (WSGI app, `wsgi:application`)
- **Production server:** Gunicorn 23 (gthread workers)
- **Database:** PostgreSQL 16 (psycopg2-binary 2.9)
- **Data processing:** pandas 2.2, requests, python-dotenv
- **Testing:** pytest 8.3
- **Container:** Docker (python:3.12-slim, no build toolchain)
- **Hosting target:** Railway (Dockerfile builder + managed Postgres)

## Repository layout

See spec §55 — `app/` (layered backend), `frontend/`, `data/` (raw/processed/samples, raw never committed), `scripts/`, `tests/`, `migrations/`, `docs/`.

## Status: Phases 1–4 — data foundation, statistical engine, evidence pages, verified investigation (implemented)

Reproducible FAERS ingestion pipeline: **download → parse → validate → dedup/version handling → normalize → PostgreSQL → data-quality report**.

### Setup

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env            # adjust DATABASE_URL if needed
.venv/bin/python scripts/create_databases.py
.venv/bin/python scripts/migrate.py          # dev DB
.venv/bin/python scripts/migrate.py --test   # test DB
```

Activating `.venv` is optional: a bare `pytest`, `python scripts/<tool>.py` or `./scripts/<tool>.py` run on any interpreter (Anaconda base, Homebrew, system `python3`) detects — via `app/bootstrap.py` — that a pinned dependency such as `psycopg2` is missing and silently re-runs the same command under `.venv/`, keeping the exit code. In a complete interpreter (CI, Docker, an activated virtualenv) the bootstrap does nothing at all.

To see which interpreter a command would actually run under, and whether that fallback is armed, ask the bootstrap itself:

```bash
python -m app.bootstrap --check
```

It prints the repository root, the running interpreter, the pinned-dependency status, the `.venv/` target, the interpreter the bootstrap would *select*, and a machine-readable `venv_fallback_armed: true|false` line naming the condition behind it. Exit codes: **0** = configuration valid and an interpreter resolvable (complete here, or armed to re-run under `.venv/`), **1** = invalid or unresolvable (no `.venv/`, a broken `.venv/`, or an invocation that cannot be replayed), **2** = bad usage — so it doubles as a pre-flight probe in a CI job or runbook step before the real command is attempted — both project workflows open with it, so a misconfigured runner fails in seconds rather than minutes into the real work. It is strictly read-only: it never creates or repairs `.venv/`, never invokes pip, and never opens the database or the network.

One caveat the self-test makes explicit: replaying a command line normally reads `sys.orig_argv`, which only exists on Python 3.10+. Interpreters older than that — notably macOS's `/usr/bin/python3` shim, which is 3.9 — have no real command line, so the bootstrap reconstructs one from what such an interpreter does keep (`sys.argv`, `__main__.__spec__`, and runpy's frame in the instant before the spec exists) and replays exactly as usual. The reconstruction cannot recover interpreter flags (`-i`, `-O`, `-X`), and an invocation that leaves no trace at all — a REPL, `python -c`, `python -` — still refuses with a message naming the interpreter's age and tells you to activate `.venv` instead.

### Doctor

The self-test answers one question — which interpreter would this command run under? The doctor answers the rest of the local setup in one pass:

```bash
python scripts/doctor.py            # offline; add --network to also ping DailyMed
```

It prints one `PASS` / `WARN` / `FAIL` line per check: the interpreter and bootstrap state in force, every `requirements.txt` pin importable *at the pinned version* (version drift included), `.venv/`'s own interpreter and whether it is the one the bootstrap would select, the database's reachability and current migration head, the schema tables the application expects, whether `FAERS_DATA_PATH` and `REFERENCE_DATA_PATH` resolve, the investigation gate's state, and the DailyMed reachability when `--network` is given. Exit codes: **0** = no FAIL, **1** = at least one FAIL, **2** = bad usage. The checks are read-only and the whole pass takes a couple of seconds. An `--apply` flag can repair the safe subset automatically (re-running `scripts/migrate.py` against the app database and, when `FAERS_DATA_PATH` points at real archives, resuming a partial ingestion); `--apply` never invokes pip and never downloads data, so an empty `FAERS_DATA_PATH` is reported and left alone rather than silently treated as a fresh install.

### Corpus load (8 quarters, 2024Q1–2025Q4)

```bash
# 1. Download the FAERS quarterly archives (network)
python scripts/download_faers.py

# 2. Ingest, dedupe across quarters, normalize, load
python scripts/run_ingestion.py

# 3. Recompute the PRR/ROR screen over the loaded background
python scripts/compute_signals.py --mode both --min-cases 3

# 4. Optional but needed for label coverage: FDA SPL label chunks (DailyMed, network)
python scripts/ingest_labels.py

# 5. Optional: precompute the dossiers the signal-page panel serves
python scripts/precompute_dossiers.py
```

Steps 1 and 2 default to `FAERS_QUARTERS` (`2024q1`–`2025q4`), so the corpus in this README is the no-argument default; pass `--quarters` to load a subset. `docs/runbooks/corpus-load.md` is the operator's runbook for this step, including a load that is interrupted part-way.

After that, a new quarter is one command: `refresh_quarter.py` downloads, ingests, recomputes the screen, then re-runs the label-concordance, regime, quarterly-profile and confounding audits and precomputes dossiers, verifying each stage before the next and writing a report to `data/processed/`. Ingestion takes a single-writer advisory lock, so never run two ingestion or refresh jobs at once; long loads belong in a job runner with a generous timeout, not in a request. Keep `FAERS_DATA_PATH` on a volume if you plan to re-ingest — the extracted archives are the bulk of the storage and are cheap to reuse. The SIDER reference files (label-concordance validation, ~1,300 drugs) are **not** in the repository or the image: mount them read-only at `/srv/pharmasignal/data/reference` as in the `docker run` example. Without them the app still runs and every label check reports `unknown` rather than guessing, and the concordance refresh stage is skipped instead of failed.

### Smoke test after deploying

```bash
curl -fsS http://<host>/healthz          # {"status": "ok", ...}
curl -fsS http://<host>/readyz           # {"status": "ready", "database": "ok"}
curl -fsS -o /dev/null -w '%{http_code}\n' http://<host>/signals
```

`/api/investigate` validates its parameters before it looks at configuration, so a request missing `drug` or `event` answers `400` even while the route is disabled. With both present it answers `503` until `INVESTIGATION_TOKEN_SECRET` (or `ADMIN_API_KEY`) is set, and `401` when it is enabled and the caller's token is missing or expired. `python scripts/doctor.py` inside the same environment is the fastest way to see the interpreter, the configuration, the migration state and the investigation gate in one pass.

## Documentation

- `docs/plans/01-repository-assessment-and-gap-analysis.md`
- `docs/plans/02-implementation-plan.md`
- `docs/plans/03-dependency-plan.md`
- `docs/plans/04-database-migration-plan.md`

(README grows per spec §57 as phases land: methodology, limitations, installation, running the pipeline, tests. Deployment is covered above.)
