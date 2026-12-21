"""PharmaSignal Flask application & REST API (spec §40, §46, §47).

Layered architecture: routes -> services -> repositories.
Routes only parse, call, and serialize.
"""
from __future__ import annotations

import csv
import hmac
import io
import os
from functools import wraps
from pathlib import Path

import psycopg2
from flask import (
    Blueprint,
    Flask,
    abort,
    current_app,
    jsonify,
    render_template,
    request,
    stream_with_context,
    url_for,
)
from werkzeug.exceptions import HTTPException

from app.config import settings
from app.services.refresh_service import RefreshService
from app.services.signal_service import EXPORT_COLUMNS, SignalService
from app.services.system_service import SystemService

api_bp = Blueprint("api", __name__, url_prefix="/api")
pages_bp = Blueprint("pages", __name__)
probe_bp = Blueprint("probe", __name__)


def _system_service() -> SystemService:
    return SystemService(current_app.config["DATABASE_URL"])


def _signal_service() -> SignalService:
    return SignalService(current_app.config["DATABASE_URL"])


def _refresh_service() -> RefreshService:
    return RefreshService(current_app.config["DATABASE_URL"],
                          runner=current_app.config.get("REFRESH_RUNNER"))


# Routes that act on a credential: a pair token ("/investigate") or the admin
# key ("/admin/*"). A wildcard CORS grant there would let any page that holds
# one spend seconds of work from a foreign origin, and it contradicts the model
# in app/api/protection.py — tokens are readable from our HTML precisely because
# pages are not CORS-readable elsewhere. Nothing consumes these routes
# cross-origin; the browser client is served by this same app.
_GATED_API_PREFIXES = ("/api/investigate", "/api/admin/")


def _cors_readable(path: str) -> bool:
    """Whether a response may be read by another origin.

    Public read endpoints answer with corpus figures that are already on the
    pages, so a wildcard is harmless there. The credentialed routes are not
    advertised cross-origin at all.
    """
    return path.startswith("/api/") and not path.startswith(_GATED_API_PREFIXES)


def _require_admin(view):
    """Admin guard for /api/admin/*: shared secret, constant-time compare.

    No key configured -> 503 (endpoint disabled, misconfiguration visible
    instead of silently open or silently locked). Wrong/missing -> 401.
    """
    @wraps(view)
    def wrapper(*args, **kwargs):
        configured = settings.admin_api_key()
        if not configured:
            return jsonify({
                "status": "error",
                "message": "Admin API disabled: ADMIN_API_KEY is not "
                           "configured (see .env.example)",
            }), 503
        supplied = ""
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            supplied = auth[len("Bearer "):].strip()
        supplied = supplied or request.headers.get("X-Admin-Key", "").strip()
        if not supplied or not hmac.compare_digest(supplied, configured):
            return jsonify({"status": "error",
                            "message": "Unauthorized"}), 401
        return view(*args, **kwargs)

    return wrapper


# ============================================================================
# API Endpoints (spec §47)
# ============================================================================

# ============================================================================
# Orchestrator probes (gunicorn / Docker HEALTHCHECK / load balancer)
# ============================================================================

@probe_bp.get("/healthz")
def healthz():
    """Liveness: this worker is up and can answer. No database involved.

    Kept separate from readiness on purpose: a database blip must not restart
    a healthy process, and a wedged process must not keep receiving traffic
    just because the database answers.
    """
    return jsonify({"status": "ok", "service": "pharmasignal-api"}), 200


@probe_bp.get("/readyz")
def readyz():
    """Readiness: can this worker serve a page?

    Every page reads the corpus, so an unreachable database means 503 and the
    load balancer stops sending work here until it is back. The probe is one
    `SELECT 1` on a fresh connection — it never runs a page query.
    """
    from app.repositories.system_repository import check_database

    ok, error = check_database(current_app.config["DATABASE_URL"])
    if ok:
        return jsonify({"status": "ready", "database": "ok"}), 200
    return jsonify({"status": "not ready", "database": "unavailable",
                    "error": error}), 503


@api_bp.get("/health")
def health():
    payload, status = _system_service().health()
    return jsonify(payload), status


@api_bp.get("/data-quality")
def data_quality():
    payload, status = _system_service().data_quality()
    return jsonify(payload), status


@api_bp.get("/dashboard/stats")
def dashboard_stats():
    payload = _signal_service().get_dashboard_stats()
    return jsonify(payload), 200


@api_bp.get("/signals")
def list_signals():
    screened_only = request.args.get("screened_only", "").lower() in ("true", "1", "yes")
    prr_screen = None
    if "prr_screen" in request.args:
        prr_screen = request.args.get("prr_screen", "").lower() in ("true", "1", "yes")
    ror_screen = None
    if "ror_screen" in request.args:
        ror_screen = request.args.get("ror_screen", "").lower() in ("true", "1", "yes")

    res = _signal_service().list_signals(
        drug=request.args.get("drug"),
        event=request.args.get("event"),
        mode=request.args.get("mode", "all"),
        screened_only=screened_only,
        prr_screen=prr_screen,
        ror_screen=ror_screen,
        min_cases=request.args.get("min_cases", 3),
        sort_by=request.args.get("sort_by", "a"),
        order=request.args.get("order", "desc"),
        page=request.args.get("page", 1),
        page_size=request.args.get("page_size", 25),
    )
    return jsonify(res), 200


@api_bp.get("/signals/<int:signal_id>")
def get_signal_detail(signal_id: int):
    payload, status = _signal_service().get_signal_detail(signal_id)
    return jsonify(payload), status


@api_bp.route("/investigate", methods=["GET", "POST"])
def api_investigate():
    """Serve the panel's verified dossier, computing it only when none is stored.

    A dossier precomputed at ingest (app.services.investigation_service) is
    answered before either limit: it is a few indexed reads of data already
    computed, not a workflow run.

    Everything else is seconds of database work per call, so it is gated in
    three steps: a page token (or the admin key), a per-client rate limit, and
    a global in-flight cap. See app.api.protection for what each one is for.
    """
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        drug = payload.get("drug")
        event = payload.get("event")
        mode = payload.get("mode", "all")
        investigation_type = payload.get("investigation_type", "comprehensive")
    else:
        drug = request.args.get("drug")
        event = request.args.get("event")
        mode = request.args.get("mode", "all")
        investigation_type = request.args.get("investigation_type", "comprehensive")

    if not drug or not str(drug).strip():
        return jsonify({"status": "error", "message": "Missing 'drug' parameter"}), 400
    if not event or not str(event).strip():
        return jsonify({"status": "error", "message": "Missing 'event' parameter"}), 400

    from app.api import protection

    # 1. Auth: page token bound to this pair, or the admin key.
    supplied_key = ""
    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("Bearer "):
        supplied_key = authorization[len("Bearer "):].strip()
    supplied_key = supplied_key or request.headers.get("X-Admin-Key", "").strip()
    token = (request.headers.get("X-Investigation-Token", "").strip()
             or request.args.get("token", "").strip())
    if not protection.is_authorized(supplied_key, token, str(drug), str(event)):
        if not protection.is_enabled():
            return jsonify({
                "status": "error",
                "message": "Investigation API disabled: set "
                           "INVESTIGATION_TOKEN_SECRET (or ADMIN_API_KEY) to "
                           "enable it (see .env.example)",
            }), 503
        return jsonify({
            "status": "error",
            "message": "Unauthorized: missing or expired investigation "
                       "token (reload the signal page)",
        }), 401

    from app.services.investigation_service import InvestigationService

    drug_clean = str(drug).strip().upper()
    event_clean = str(event).strip().upper()
    mode_value = str(mode)
    type_value = str(investigation_type)
    service = InvestigationService(current_app.config["DATABASE_URL"])

    # 2. Stored dossier: answered before either limit. The signal panel runs
    #    as soon as it is on screen, so without this every reader of a page
    #    spends a rate-limit token and an in-flight slot on the same answer.
    stored = service.stored(drug_clean, event_clean, mode_value, type_value)
    if stored is not None:
        return jsonify(stored.payload()), 200

    # 3. Rate limit: one client cannot loop the endpoint, token or not.
    retry_after = protection.limiter().consume(protection.client_key(request))
    if retry_after is not None:
        return (jsonify({
            "status": "error",
            "message": "Too many investigations from this client; retry in "
                       f"{retry_after:.0f}s",
        }), 429, protection.retry_after_header(retry_after))

    # 4. Concurrency: many clients cannot stack multi-second queries at once.
    if not protection.guard().try_acquire():
        return (jsonify({
            "status": "error",
            "message": "The investigation service is busy; retry in a few "
                       "seconds",
        }), 503, {"Retry-After": "5"})

    try:
        dossier = service.compute(drug_clean, event_clean, mode_value, type_value)
        if not dossier.report:
            return jsonify({"status": "error", "message": "Investigation produced no report"}), 500
        return jsonify(dossier.payload()), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": f"Investigation failed: {exc}"}), 500
    finally:
        protection.guard().release()


@api_bp.get("/drugs/<path:drug>")
def get_drug_profile(drug: str):
    payload, status = _signal_service().get_drug_profile(drug)
    return jsonify(payload), status


@api_bp.get("/events/<path:event>")
def get_event_profile(event: str):
    payload, status = _signal_service().get_event_profile(event)
    return jsonify(payload), status


@api_bp.get("/focus-drugs")
def focus_drugs():
    payload = _signal_service().get_focus_drugs()
    return jsonify(payload), 200


@api_bp.get("/search/drugs")
def search_drugs():
    q = request.args.get("q", "")
    try:
        limit = int(request.args.get("limit", 10))
    except (ValueError, TypeError):
        limit = 10
    payload = _signal_service().search_drugs(q, limit=limit)
    return jsonify(payload), 200


@api_bp.post("/admin/refresh")
@_require_admin
def admin_refresh_start():
    """Start a quarterly refresh job (download -> ingest -> signals ->
    concordance). Returns 202 with a job id; poll the status URL."""
    payload = request.get_json(silent=True) or {}
    result, status = _refresh_service().start(payload)
    return jsonify(result), status


@api_bp.get("/admin/refresh")
@_require_admin
def admin_refresh_list():
    result, status = _refresh_service().list_jobs(request.args.get("limit", 20))
    return jsonify(result), status


@api_bp.get("/admin/refresh/<int:job_id>")
@_require_admin
def admin_refresh_status(job_id: int):
    result, status = _refresh_service().status(job_id)
    return jsonify(result), status


@api_bp.get("/search/events")
def search_events():
    q = request.args.get("q", "")
    try:
        limit = int(request.args.get("limit", 10))
    except (ValueError, TypeError):
        limit = 10
    payload = _signal_service().search_events(q, limit=limit)
    return jsonify(payload), 200


# Rows per CSV export. A filter can match a million pairs; the page reports the
# untruncated total beside the link, so the cap is never silent.
EXPORT_ROW_LIMIT = 10_000


def _signal_filters_from_args() -> dict:
    """The list's filter set, parsed once for the page and the export."""
    screened_raw = request.args.get("screened_only")
    return {
        "drug": (request.args.get("drug") or "").strip() or None,
        "event": (request.args.get("event") or "").strip() or None,
        "mode": request.args.get("mode", "all"),
        # The page opens on screened pairs; unchecking the box sends 0.
        "screened_only": True if screened_raw is None
        else screened_raw.lower() in ("1", "true", "yes", "on"),
        "min_cases": request.args.get("min_cases", 3),
        "sort_by": request.args.get("sort_by", "a"),
        "order": request.args.get("order", "desc"),
    }


# ============================================================================
# Web Pages (spec §14–17, §40)
# ============================================================================

# The home page's editorial case files, as (drug, reaction) pairs. Each is
# offered only when this corpus holds both sides: the copy was written for the
# full FAERS corpus, and a flagship link that 404s is worse than an absent one.
CASE_FILE_PAIRS = (
    ("DAPAGLIFLOZIN", "DEATH"),
    ("DEPO-PROVERA", "MENINGIOMA"),
    ("DUPIXENT", "CONDITION AGGRAVATED"),
    ("ORGOVYX", "FATIGUE"),
)


@pages_bp.get("/")
def index():
    # Phase 3.1: the landing page is a question and a search box, not a wall of
    # statistics. It reads the live corpus facts for its own colophon.
    service = _signal_service()
    corpus = service.get_corpus_facts()
    # Nothing is offered until this corpus can answer for it: every case file
    # and every chip is a link, and a link to a pair that is not loaded is a
    # 404. A shape the repository did not return degrades to "nothing to
    # offer", never to a half-rendered section.
    featured = {"drugs": [], "events": [],
                "examples": {"drugs": [], "events": []},
                "case_files_shown": 0}
    if corpus.get("cases_current"):
        presence = service.get_featured_presence(
            [drug for drug, _ in CASE_FILE_PAIRS],
            [event for _, event in CASE_FILE_PAIRS])
        examples = presence.get("examples") or {}
        featured.update(
            drugs=presence.get("drugs") or [],
            events=presence.get("events") or [],
            examples={"drugs": examples.get("drugs") or [],
                      "events": examples.get("events") or []},
        )
        featured["case_files_shown"] = sum(
            drug in featured["drugs"] and event in featured["events"]
            for drug, event in CASE_FILE_PAIRS)
    return render_template("home.html", corpus=corpus, featured=featured,
                           active_nav="search")


@pages_bp.get("/dashboard")
def dashboard_page():
    service = _signal_service()
    stats = service.get_dashboard_stats()
    return render_template(
        "dashboard.html",
        stats=stats,
        corpus=service.get_corpus_facts(),
        active_nav="dashboard",
    )


@pages_bp.get("/signals")
def signals_page():
    # Phase 3.4: one dense table, filters in the URL, same filters behind the
    # CSV export so the file always matches what is on screen.
    filters = _signal_filters_from_args()
    service = _signal_service()
    signals_data = service.list_signals(
        **filters,
        page=request.args.get("page", 1),
        page_size=25,
        # Optional acceleration for the Next link; the page number above stays
        # the contract, and a missing or stale cursor just means an OFFSET read.
        cursor=request.args.get("cursor"),
    )
    return render_template(
        "signals.html",
        signals=signals_data,
        filters=signals_data["filters"],
        corpus=service.get_corpus_facts(),
        export_limit=EXPORT_ROW_LIMIT,
        active_nav="signals",
    )


# CSV chunks are handed to the client once this much text has accumulated:
# roughly a batch of 500 rows, so the process holds one batch, not the file.
CSV_CHUNK_BYTES = 256 * 1024


@pages_bp.get("/signals.csv")
def signals_csv():
    """The filtered list as a capped, streamed CSV.

    The cap bounds the file; the statement budget bounds the query. Rows arrive
    from a server-side cursor in batches and are written out chunk by chunk, so
    a 10,000-row download costs one batch of memory instead of the whole list
    (~37 MB measured before this on a 2 M-pair corpus). The untruncated count
    is taken before the first byte is sent, which is why a filter that is too
    broad still answers 503 rather than a half-written file; a cancel during
    the body leaves the chunked response unterminated, so the browser reports a
    failed download instead of a short one that looks whole.
    """
    filters = _signal_filters_from_args()
    total, batches = _signal_service().stream_export_signals(
        **filters, limit=EXPORT_ROW_LIMIT
    )

    def generate():
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=EXPORT_COLUMNS,
                                extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for batch in batches:
            writer.writerows(batch)
            if buffer.tell() >= CSV_CHUNK_BYTES:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate(0)
        if buffer.tell():
            yield buffer.getvalue()

    response = current_app.response_class(stream_with_context(generate()),
                                          mimetype="text/csv")
    response.headers["Content-Disposition"] = (
        'attachment; filename="pharmasignal-signals.csv"'
    )
    # LIMIT guarantees exactly this many rows, counted without reading them.
    response.headers["X-Export-Rows"] = str(min(total, EXPORT_ROW_LIMIT))
    response.headers["X-Export-Total"] = str(total)
    return response


@pages_bp.get("/signals/<int:signal_id>")
def signal_detail_page(signal_id: int):
    # Phase 3.3: verdict first, then the number in plain words, the evidence,
    # and the arithmetic — all composed by the service from existing modules.
    service = _signal_service()
    detail, status = service.get_signal_page(signal_id)
    if status != 200 or not detail:
        abort(404)
    # The investigation panel calls /api/investigate, which is rate limited and
    # requires proof this pair was rendered by us: a short-lived HMAC over the
    # pair, readable only from this page's HTML.
    from app.api import protection

    # The 2x2 cells link here: one masked, paginated page of the reports behind
    # the selected cell (?cell=a&page=2), read with the signal's own mode.
    drill = service.get_case_cell(
        detail,
        cell=request.args.get("cell", "a"),
        page=request.args.get("page", 1),
    )

    # The citation block quotes the same fingerprint a stored dossier is keyed
    # on, so a reader can compare this page's figures with the dossier's.
    from app.repositories.dossier_repository import figures_fingerprint
    from app.services.citation import signal_citation

    corpus = service.get_corpus_facts()
    citation = signal_citation(
        drug=detail["drug"],
        event=detail["event"],
        signal_id=detail["signal_id"],
        fingerprint=figures_fingerprint(detail),
        corpus=corpus,
        url=request.base_url,
        primary_suspect=detail["primary_suspect_mode"],
    )

    return render_template(
        "signal.html", signal=detail,
        corpus=corpus,
        citation=citation,
        drill=drill,
        investigation_token=protection.mint_pair_token(
            detail["drug"], detail["event"]),
        active_nav="signals")


@pages_bp.get("/changes")
def changes_page():
    # The quarterly refresh report: a read-only diff between the two latest
    # loaded quarters, from stored scores and dossier fingerprints.
    from app.services.changes_service import ChangesService

    report = ChangesService(
        current_app.config["DATABASE_URL"]).refresh_report()
    return render_template(
        "changes.html",
        report=report,
        corpus=_signal_service().get_corpus_facts(),
        active_nav="changes",
    )


@pages_bp.get("/dossiers/<int:copy_id>")
def dossier_page(copy_id: int):
    """The permalink for one stored dossier: server-rendered, printable.

    Deliberately independent of /api/investigate and of the signal page's
    script: it reads the stored copy and nothing else, so a link keeps working
    — and keeps its own figures — after the tab that produced it is closed.
    """
    from app.services.investigation_service import InvestigationService

    dossier = InvestigationService(
        current_app.config["DATABASE_URL"]).published(copy_id)
    if not dossier:
        abort(404)

    from app.services.citation import dossier_citation

    corpus = _signal_service().get_corpus_facts()
    citation = dossier_citation(
        dossier_id=dossier["id"],
        drug=dossier["drug"],
        event=dossier["event"],
        # Both columns are NOT NULL on a stored copy, so neither needs a
        # fallback the page could reach.
        fingerprint=dossier["figures_fingerprint"],
        corpus=corpus,
        url=request.base_url,
        checked_at=dossier["computed_at"].isoformat(timespec="seconds"),
    )
    return render_template(
        "dossier.html",
        dossier=dossier,
        corpus=corpus,
        citation=citation,
        active_nav="signals",
    )


@pages_bp.get("/drugs/<path:drug>")
def drug_detail_page(drug: str):
    # Phase 3.2: the drug page is the centre of the product. Header counts come
    # from the profile; the table is one filtered, sorted, paginated page of
    # screened reactions fetched in SQL (never in Python memory).
    service = _signal_service()
    profile, status = service.get_drug_profile(drug)
    if status != 200 or not profile:
        abort(404)

    corpus = service.get_corpus_facts()
    quarters = corpus["quarters"]
    include_admin = request.args.get("admin") in ("1", "true", "on")
    reactions = service.get_drug_reactions(
        drug,
        sort_by=request.args.get("sort", "a"),
        order=request.args.get("order", "desc"),
        min_cases=request.args.get("min_cases", 3),
        page=request.args.get("page", 1),
        include_admin_terms=include_admin,
        quarters=quarters,
    )

    # Zero-fill the volume series so the bars share the corpus x axis.
    counts = {row["quarter"]: row["cases"] for row in profile.get("quarterly_trend", [])}
    volume = [{"quarter": q, "cases": int(counts.get(q, 0))} for q in quarters]
    ps_cases = next(
        (row["cases"] for row in profile.get("roles", []) if row["role"] == "PS"), 0
    )

    return render_template(
        "drug.html",
        profile=profile,
        corpus=corpus,
        volume=volume,
        ps_cases=ps_cases,
        reactions=reactions,
        include_admin=include_admin,
        active_nav="signals",
    )


@pages_bp.get("/events/<path:event>")
def event_detail_page(event: str):
    service = _signal_service()
    profile, status = service.get_event_profile(event)
    if status != 200 or not profile:
        abort(404)
    return render_template(
        "event_detail.html",
        profile=profile,
        corpus=service.get_corpus_facts(),
        active_nav="signals",
    )


@pages_bp.get("/data-quality")
def data_quality_page():
    # Phase 1.3: hand the whole payload to the template so the page reads one
    # flat, documented schema (dq.audit) instead of digging through three
    # nested copies of the stored report.
    dq, status = _system_service().data_quality()
    report = dq.get("report") if (dq and isinstance(dq, dict)) else None
    return render_template(
        "data_quality.html",
        dq=dq,
        report=report,
        loading=(status == 202),
        corpus=_signal_service().get_corpus_facts(),
        active_nav="quality",
    )


@pages_bp.get("/favicon.ico")
def favicon_ico():
    """Answer the legacy favicon request with the artwork already shipped.

    Chrome asked for /favicon.ico on every load even with the SVG icon
    declared in <head>, and the 404 was the only console error the site
    produced (confirmed in the server log). Same bytes, correct type.
    """
    response = current_app.send_static_file("favicon.svg")
    response.headers["Content-Type"] = "image/svg+xml"
    return response


@pages_bp.get("/styleguide")
def styleguide_page():
    # Phase 2: hidden reference page for the design system. Deliberately not
    # linked from the navigation and marked noindex; it reads no database.
    response = current_app.response_class(
        render_template("styleguide.html"), mimetype="text/html"
    )
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


# ============================================================================
# Error Handling & Factory
# ============================================================================

# ---------------------------------------------------------------------------
# Error pages
# ---------------------------------------------------------------------------
# A wrong link used to answer with 66 bytes of unstyled <h1>. The editorial case
# files are the most valuable content on the site and the easiest thing to
# share, so the page behind a dead one has to look like the product and offer
# the way back.
#
# Copy is per status, not per exception: someone who mistyped a drug name and
# someone who followed a case file from another corpus release need the same
# thing. The pages deliberately read no database — a 500 or a query timeout
# must not fail a second time while rendering the first failure. One entry per
# status: heading, explanation, and the standing detail a reader gets only
# when nothing more specific was said.
_ERROR_PAGES: dict[int, tuple[str, str, str | None]] = {
    404: (
        "Page not found",
        ("That page, drug, reaction or dossier is not in the corpus this server "
         "has loaded."),
        ("A link may point at a case file written for a different corpus "
         "release, or the address may be mistyped."),
    ),
    500: (
        "Something went wrong",
        ("The page could not be built. The failure was logged; reloading may "
         "clear it."),
        ("Nothing is wrong with the shell you are reading this in: only this "
         "page failed."),
    ),
    503: (
        "This view took too long",
        "The query behind this page outran its time budget.",
        None,
    ),
}


def _error_page(status: int, message: str | None = None,
                heading: str | None = None):
    """The styled page for an error status, or None if rendering it fails.

    Statuses with no copy of their own (405, 413, ...) pass Werkzeug's own
    name and description through.
    """
    default_heading, explanation, detail = _ERROR_PAGES.get(
        status, ("Something went wrong", "", None))
    try:
        html = render_template(
            "error.html",
            status_code=status,
            heading=heading or default_heading,
            explanation=(message or explanation
                         or "The request could not be completed."),
            # A caller's message is the whole story; the standing detail next
            # to it would only contradict it.
            detail=None if message else detail,
        )
    except Exception:  # an error page must not raise
        current_app.logger.exception("Could not render the %s page", status)
        return None
    return current_app.response_class(html, status=status, mimetype="text/html")


def _error_response(status: int, *, message: str | None = None,
                    heading: str | None = None, api_message: str | None = None):
    """One failure answered three ways: JSON, the styled page, plain text.

    The plain body is the last resort when the template itself fails, so a
    broken template can never turn a 404 into a 500. Every handler below goes
    through here rather than repeating the same three branches.
    """
    heading = heading or _ERROR_PAGES.get(
        status, ("Something went wrong", "", None))[0]
    if request.path.startswith("/api/"):
        return jsonify({"status": "error",
                        "message": api_message or message or heading}), status
    page = _error_page(status, message, heading)
    if page is not None:
        return page
    return f"<h1>{status} {heading}</h1>", status


def _handle_query_timeout(exc: BaseException):
    """A read that outran its statement budget is a 503, not a server fault.

    PostgreSQL cancels the statement (see app/repositories/pool.py), the
    connection stays healthy, and the reader is told what to change instead of
    waiting on a worker that was eventually going to be killed by gunicorn.
    """
    current_app.logger.warning("Statement cancelled by its time budget on %s: %s",
                               request.path, exc)
    message = ("This view took longer than its time budget. Narrow the filter "
               "(a drug, a reaction, a higher case floor) and try again.")
    return _error_response(503, message=message)


def _handle_500(exc: BaseException):
    # Secure error responses (spec §48): no stack traces to clients.
    current_app.logger.error("Unhandled exception: %s", exc, exc_info=True)
    return _error_response(500, api_message="Internal server error")


def _handle_404(exc: BaseException):
    return _error_response(404, api_message="Not found")


def _handle_http_exception(exc: HTTPException):
    """Answer with the status Werkzeug chose, not a 500.

    The catch-all `Exception` handler below would otherwise swallow every
    HTTPException — a POST to a GET-only page (405), an oversized body (413) —
    and report it as a server error with a logged traceback. Flask resolves
    handlers along the exception's MRO, so this one wins and the response keeps
    its own code and headers, `Allow` on a 405 included.

    Pages get the same shell as a 404 rather than Werkzeug's bare body; the
    API keeps answering JSON.
    """
    response = exc.get_response()
    if request.path.startswith("/api/"):
        response.set_data(jsonify({"status": "error",
                                  "message": exc.description}).get_data())
        response.content_type = "application/json"
        return response
    page = _error_page(exc.code or 500, message=exc.description,
                       heading=exc.name)
    if page is None:
        return response
    # `Allow` on a 405 is the only header of the original response that still
    # means something once its body has been replaced.
    if "Allow" in response.headers:
        page.headers["Allow"] = response.headers["Allow"]
    return page


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------
def _plural(count: int, one: str, many: str | None = None) -> str:
    """The wording for `count`: `one` for a single item, else `many` (+ "s").

    `one` is the phrase a count of one takes, not always the bare noun:
    "1 report names this drug", "1 pair matches", "1 passes screening".
    """
    return one if count == 1 else (many or f"{one}s")


def _drug_url(name: str) -> str:
    """A drug page's URL, so the path and its escaping live in one place."""
    return url_for("pages.drug_detail_page", drug=name)


def _event_url(name: str) -> str:
    """A reaction page's URL, for the same reason as `_drug_url`."""
    return url_for("pages.event_detail_page", event=name)


def create_app(database_url: str | None = None, refresh_runner=None) -> Flask:
    template_dir = Path(__file__).resolve().parents[1] / "templates"
    static_dir = Path(__file__).resolve().parents[1] / "static"

    app = Flask(
        __name__,
        template_folder=str(template_dir),
        static_folder=str(static_dir),
        static_url_path="/static",
    )
    # Validate at startup: in production a missing or malformed DATABASE_URL
    # (for example a bare password) stops the worker with a sanitized
    # DatabaseConfigError instead of answering every page with a 500 and
    # echoing the value from /readyz. scripts/migrate.py uses the same rules.
    app.config["DATABASE_URL"] = settings.resolve_database_url(database_url)
    # Test seam: inject the quarterly-refresh runner (default: the CLI
    # orchestrator, imported lazily inside the job thread).
    app.config["REFRESH_RUNNER"] = refresh_runner
    # Bound the body the server will parse. Both POST routes take a handful of
    # JSON fields, so anything larger is a mistake — or an attempt to make the
    # worker buffer a body that is read before the token is checked. Assigned,
    # not setdefault: Flask ships MAX_CONTENT_LENGTH = None, so a setdefault
    # would leave the cap disabled. Werkzeug answers 413 past it.
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

    # Custom Jinja filters
    def _number_format(val):
        if val is None:
            return "0"
        try:
            return f"{int(val):,}"
        except (ValueError, TypeError):
            return str(val)

    app.jinja_env.filters["number_format"] = _number_format

    def _number_2dp(val):
        """Grouped two-decimal figure (chi-square, ratios) — never 5437.80."""
        if val is None:
            return "—"
        try:
            return f"{float(val):,.2f}"
        except (TypeError, ValueError):
            return str(val)

    app.jinja_env.filters["number2"] = _number_2dp

    # Cache busting: stylesheet URLs carry their file's mtime, so a browser can
    # never render a page against a sheet it cached before the last edit.
    _static_dir = Path(app.static_folder)

    def _asset_url(filename: str) -> str:
        try:
            stamp = int((_static_dir / filename).stat().st_mtime)
        except OSError:
            stamp = 0
        return url_for("static", filename=filename, v=stamp)

    app.jinja_env.globals["asset_url"] = _asset_url

    # A stored dossier's permalink renders without JavaScript, from the same
    # stored text the panel draws: one markdown subset, one label URL rewrite.
    from app.services.dossier_view import label_page_url, summary_html

    app.jinja_env.filters["report_markdown"] = summary_html
    app.jinja_env.filters["label_page_url"] = label_page_url

    # The two shapes a template would otherwise repeat dozens of times:
    # `report{{ '' if n == 1 else 's' }}` and `/drugs/{{ name|urlencode }}`.
    app.jinja_env.globals.update(plural=_plural, drug_url=_drug_url,
                                 event_url=_event_url)

    # Behind a platform proxy the app must read the forwarded scheme and host,
    # or every citation and permalink it prints names the internal address.
    # Measured through the preview proxy: the cite block printed
    # http://10.90.0.43:3000/signals/5 instead of the public origin.
    # Opt-in, because trusting these headers from an untrusted hop would let a
    # client choose its own scheme and rate-limit key (see api/protection.py,
    # which reads the same switch for /api/investigate).
    if os.environ.get("TRUST_PROXY_HEADERS", "").strip().lower() in (
            "1", "true", "yes", "on"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1,
                                x_host=1, x_port=1, x_prefix=0)

    app.register_blueprint(api_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(probe_bp)
    app.register_error_handler(psycopg2.errors.QueryCanceled, _handle_query_timeout)
    app.register_error_handler(404, _handle_404)
    app.register_error_handler(HTTPException, _handle_http_exception)
    app.register_error_handler(500, _handle_500)
    app.register_error_handler(Exception, _handle_500)

    @app.before_request
    def _reject_nul_bytes():
        """A NUL byte is never data, and psycopg2 refuses to send one.

        Without this the ValueError surfaces as a 500 from every read that
        passes user text to SQL — measured on eight paths before the guard:
        /drugs/%00, /events/%00, /signals?drug=%00, /api/drugs/%00,
        /api/signals?drug=%00 and both /api/search endpoints. Rejecting it once
        at the edge fixes the class rather than each call site.
        """
        # POST is the only method a page or API here accepts, and only its JSON
        # body can carry text; form bodies are not read anywhere.
        candidates = [request.path, *request.args.values()]
        if request.method == "POST":
            payload = request.get_json(silent=True)
            if isinstance(payload, dict):
                candidates.extend(str(value) for value in payload.values())
        if not any("\x00" in value for value in candidates):
            return None
        return _error_response(
            400, heading="Bad request",
            message="Invalid character in request (NUL bytes are not accepted)")

    @app.after_request
    def _add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # One fixed policy, not a configurable one: everything the app loads is
        # served by the app, and a host that injects its own script or
        # stylesheet into the HTML (a proxied preview adding an analytics
        # beacon) is exactly what a strict default is for. Directives that
        # would only repeat default-src are left out; script-src stays because
        # loosening default-src for a future asset must not loosen scripts too.
        # form-action and base-uri have no fallback, so they are spelled out.
        #
        # No 'unsafe-inline' anywhere: every style is a class in a stylesheet
        # served from 'self'. No frame-ancestors: X-Frame-Options above already
        # says the same thing.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data:; "
            "object-src 'none'; "
            "form-action 'self'; "
            "base-uri 'self'"
        )
        # Only features Chromium recognises: it logs a console error for every
        # token it does not know ('interest-cohort', 'browsing-topics').
        response.headers["Permissions-Policy"] = (
            "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
            "magnetometer=(), microphone=(), payment=(), usb=()"
        )
        # No includeSubDomains and no preload: this app does not own its parent
        # domain, and an over-broad pin there would be someone else's outage.
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if _cors_readable(request.path):
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = (
                "Content-Type, Authorization, X-Admin-Key"
            )
        return response

    return app
