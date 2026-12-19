"""Flask application factory."""

import logging
import os

from flask import Flask, g, jsonify, request

from app.config.settings import Settings
from app.repositories.pool import ConnectionPool
from app.repositories.signal_repository import SignalRepository
from app.repositories.doc_repository import DocRepository
from app.repositories.system_repository import SystemRepository
from app.repositories.changes_repository import ChangesRepository
from app.repositories.dossier_repository import DossierRepository
from app.repositories.provenance_repository import ProvenanceRepository
from app.services.signal_service import SignalService
from app.services.system_service import SystemService
from app.services.dossier_view import DossierViewService
from app.services.citation import CitationService
from app.services.verdict_service import VerdictService
from app.services.investigation_service import InvestigationService
from app.services.changes_service import ChangesService
from app.services.case_drilldown import CaseDrilldownService
from app.agents.investigation import InvestigationAgent

logger = logging.getLogger(__name__)


def create_app(settings: Settings = None) -> Flask:
    """Create and configure the Flask application."""
    if settings is None:
        settings = Settings()

    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    app.config["SETTINGS"] = settings

    # Connection pool
    pool = ConnectionPool(settings.database_url, min_conn=2, max_conn=10)
    app.config["POOL"] = pool

    # Repositories
    signal_repo = SignalRepository(pool)
    doc_repo = DocRepository(pool)
    system_repo = SystemRepository(pool)
    changes_repo = ChangesRepository(pool)
    dossier_repo = DossierRepository(pool)
    provenance_repo = ProvenanceRepository(pool)

    # Services
    signal_service = SignalService(signal_repo, settings)
    system_service = SystemService(system_repo, settings)
    dossier_view_service = DossierViewService(dossier_repo, signal_repo)
    citation_service = CitationService(signal_repo)
    verdict_service = VerdictService()
    investigation_service = InvestigationService(signal_repo, citation_service)
    changes_service = ChangesService(changes_repo)
    case_drilldown_service = CaseDrilldownService(signal_repo)

    # Agent
    investigation_agent = InvestigationAgent(
        signal_repo=signal_repo,
        citation_service=citation_service,
        dossier_service=dossier_view_service,
        verdict_service=verdict_service,
        settings=settings,
    )

    # Store on app for access in routes
    app.config["SIGNAL_REPO"] = signal_repo
    app.config["DOC_REPO"] = doc_repo
    app.config["SYSTEM_REPO"] = system_repo
    app.config["CHANGES_REPO"] = changes_repo
    app.config["DOSSIER_REPO"] = dossier_repo
    app.config["PROVENANCE_REPO"] = provenance_repo
    app.config["SIGNAL_SERVICE"] = signal_service
    app.config["SYSTEM_SERVICE"] = system_service
    app.config["DOSSIER_VIEW_SERVICE"] = dossier_view_service
    app.config["CITATION_SERVICE"] = citation_service
    app.config["VERDICT_SERVICE"] = verdict_service
    app.config["INVESTIGATION_SERVICE"] = investigation_service
    app.config["CHANGES_SERVICE"] = changes_service
    app.config["CASE_DRILLDOWN_SERVICE"] = case_drilldown_service
    app.config["INVESTIGATION_AGENT"] = investigation_agent

    # Register blueprints
    from app.api.routes import register_routes

    register_routes(app)

    # Teardown
    @app.teardown_appcontext
    def close_pool(exception=None):
        pass  # pool manages its own lifecycle

    # Health check endpoint
    @app.route("/healthz")
    def healthz():
        return jsonify({"status": "ok"}), 200

    @app.route("/readyz")
    def readyz():
        try:
            with pool.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            return jsonify({"status": "ready"}), 200
        except Exception as e:
            logger.error("Readiness check failed: %s", e)
            return jsonify({"status": "not ready", "error": str(e)}), 503

    return app
