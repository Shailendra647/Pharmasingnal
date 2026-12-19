# PharmaSignal

> Pharmacovigilance signal detection platform over FDA FAERS data.

![Python](https://img.shields.io/badge/python-3.12-blue)
![PostgreSQL](https://img.shields.io/badge/postgresql-16-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## Live Demo

> **Live demo:** `https://<render-domain>` *(update after deploy)*

## Overview

PharmaSignal ingests FDA Adverse Event Reporting System (FAERS) quarterly data,
detects statistical safety signals using disproportionality analysis (PRR, ROR,
IC, EBGM), and presents investigation dossiers with evidence-linked citations
for pharmacovigilance review.

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, Flask, Gunicorn |
| Database | PostgreSQL 16 (psycopg2, connection pooling) |
| Frontend | Jinja2 templates, vanilla JS, CSS design system |
| Data pipeline | FAERS quarterly ingestion, dedup, signal computation |
| Deployment | Docker, Render (Blueprint) |
| Testing | pytest (unit + integration) |

## Screenshots

| Page | Screenshot |
|---|---|
| Home | ![Home](docs/screenshots/home.png) |
| Signals | ![Signals](docs/screenshots/signals.png) |
| Drug Profile | ![Drug Profile](docs/screenshots/drug-profile.png) |
| Investigation Dossier | ![Dossier](docs/screenshots/investigation-dossier.png) |
| Data Quality | ![Data Quality](docs/screenshots/data-quality.png) |

## Architecture

```
FAERS Quarterly Data (ZIP)
        │
        ▼
┌─────────────────┐
│  Ingestion      │  download → extract → transform → dedup
│  (scripts/)     │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  PostgreSQL 16  │  cases, drugs, reactions, outcomes, labels
│  (13 migrations)│
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Signal Engine  │  PRR, ROR, IC, EBGM + trend/change detection
│  (app/statistics)│
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Flask Web App  │  Dashboard, signals, drug profiles, dossiers
│  (app/)         │
└─────────────────┘
```

## Setup

### Prerequisites

- Python 3.12+
- PostgreSQL 16+

### Local Development

```bash
# Clone
 git clone https://github.com/Shailendra647/Pharmasingnal.git
 cd Pharmasingnal

# Create virtual environment
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Configure database
cp .env.example .env
# Edit .env with your DATABASE_URL

# Run migrations
python scripts/migrate.py

# Start the app
python -m flask run --port 3000
# or
 gunicorn -c gunicorn.conf.py wsgi:app
```

### Load FAERS Corpus (2025Q4)

```bash
python scripts/download_faers.py --quarter 2025Q4
python scripts/run_ingestion.py --quarter 2025Q4
python scripts/compute_signals.py --mode both --min-cases 3
```

## Deployment (Render)

This project includes a `render.yaml` Blueprint for one-click deployment on Render.

1. Fork or use this repository.
2. Go to [Render Dashboard](https://dashboard.render.com) → **New** → **Blueprint**.
3. Connect your GitHub repo and select this repository.
4. Render will detect `render.yaml` and create:
   - A web service (Docker runtime) with health check at `/readyz`
   - A managed PostgreSQL database (`pharmasignal-db`)
5. Set environment variables in the Render dashboard:
   - `DATABASE_URL` (auto-linked from the database)
   - `OPENAI_API_KEY` (optional, for LLM dossiers)
6. Deploy. First build takes ~5-10 minutes.
7. After deploy, run one-off jobs in Render shell:
   ```bash
   python scripts/migrate.py
   python scripts/download_faers.py --quarter 2025Q4
   python scripts/run_ingestion.py --quarter 2025Q4
   python scripts/compute_signals.py --mode both --min-cases 3
   ```

### Deployment (Railway) — Alternative

```bash
railway init
railway add --database postgres
railway up
railway run python scripts/migrate.py
```

Set these environment variables in Railway:
- `DATABASE_URL` (auto-provided by Railway Postgres)
- `PORT` (auto-provided by Railway)
- `OPENAI_API_KEY` (optional)

## Testing

```bash
pytest tests/unit -q        # ~654 unit tests
pytest tests/integration -q  # ~217 integration tests
```

## Project Structure

```
app/           # Flask application (api, services, repositories, templates)
scripts/       # Data pipeline and maintenance scripts
migrations/    # 13 SQL migration files
 tests/         # Unit and integration tests
docs/          # Documentation, runbooks, screenshots
```

## License

MIT
