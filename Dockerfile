# PharmaSignal — production image.
#
#   docker build -t pharmasignal .
#   docker run --rm -p 8000:8000 \
#     -e DATABASE_URL=postgresql://user:pass@host:5432/pharmasignal \
#     -e INVESTIGATION_TOKEN_SECRET=... \
#     -v "$PWD/data/reference:/srv/pharmasignal/data/reference:ro" \
#     pharmasignal
#
# Serves with gunicorn (gthread workers, see gunicorn.conf.py). Flask's
# development server is not used anywhere in this image.
#
# The SIDER reference files are mounted rather than baked in: they are not
# committed to the repository (README explains the download). Without them the
# app still runs, and label checks honestly report "unknown" instead of
# guessing — but mounting them is what makes /signals show label coverage.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

# No build toolchain: psycopg2-binary ships its own libpq, and nothing here
# compiles. Keep the OS layer empty so the image stays small and patchable.
WORKDIR /srv/pharmasignal

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Only what the server imports at runtime. Tests, docs, screenshots, raw FAERS
# downloads and local reports stay out (see .dockerignore).
COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
COPY wsgi.py gunicorn.conf.py ./

# Unprivileged user: the app never needs to write to its own tree.
RUN useradd --create-home --uid 10001 app \
    && chown -R app:app /srv/pharmasignal
USER app

EXPOSE 8000

# Readiness, not liveness: /readyz returns 503 while PostgreSQL is unreachable,
# so the orchestrator stops routing to this container instead of restarting a
# process that is fine. /healthz is the restart signal.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, sys, urllib.request; \
port = os.environ.get('PORT', '8000'); \
sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{port}/readyz', timeout=4).status == 200 else 1)"

CMD ["gunicorn", "--config", "gunicorn.conf.py", "wsgi:application"]
