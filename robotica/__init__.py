"""Robotics competition API (Flask + MongoDB)."""

import logging
import os
from importlib import resources

from flask import Flask, Response
from flask_cors import CORS
from pymongo.errors import PyMongoError

from robotica import db, observability
from robotica.errors import register_error_handlers
from robotica.json_provider import MongoJSONProvider
from robotica.routes import analytics, events, ranking, robots
from robotica.seed import register_seed_command, seed_if_empty

__version__ = "1.2.0"

log = logging.getLogger("robotica")


def _cors_origins(raw: str) -> str | list[str]:
    """Parse ``CORS_ORIGINS``: ``*`` or a comma-separated list of origins."""
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if not origins or origins == ["*"]:
        return "*"
    return origins


def _flag(value: object) -> bool:
    """Boolean setting from the environment: ``1``, ``true``, ``yes`` or ``on`` (any case)."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _configure_logging(level: str) -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.setLevel(level.upper())


def create_app(config: dict | None = None) -> Flask:
    """Application factory.

    Settings come from environment variables and can be overridden by ``config``
    (used by the tests):

    - ``MONGO_URI``: connection string, database name included
    - ``CORS_ORIGINS``: ``*`` (default) or a comma-separated list of allowed origins
    - ``LOG_LEVEL``: ``INFO`` by default
    - ``SEED_ON_START``: ``true`` loads the sample competition at startup when the database is empty
    """
    app = Flask(__name__)
    app.json = MongoJSONProvider(app)
    app.config.update(
        MONGO_URI=os.environ.get("MONGO_URI", "mongodb://localhost:27017/robotica"),
        CORS_ORIGINS=os.environ.get("CORS_ORIGINS", "*"),
        LOG_LEVEL=os.environ.get("LOG_LEVEL", "INFO"),
        SEED_ON_START=os.environ.get("SEED_ON_START", "false"),
    )
    if config:
        app.config.update(config)

    _configure_logging(app.config["LOG_LEVEL"])

    # The web dashboard reads the API from another origin
    CORS(
        app,
        resources={r"/api/*": {"origins": _cors_origins(app.config["CORS_ORIGINS"])}},
        expose_headers=["X-Total-Count", "Link", "X-Request-ID", "Content-Disposition", "X-Row-Count"],
    )

    db.init_app(app)
    if _flag(app.config["SEED_ON_START"]):
        seed_if_empty(app.extensions["mongo_db"])
    observability.init_app(app, __version__)
    register_error_handlers(app)
    register_seed_command(app)

    app.register_blueprint(robots.bp)
    app.register_blueprint(events.bp)
    app.register_blueprint(ranking.bp)
    app.register_blueprint(analytics.bp)

    @app.get("/health")
    def health():
        """Liveness + database check, used by Docker and the load balancer."""
        try:
            db.get_db().command("ping")
        except PyMongoError as error:
            log.warning("health check failed: %s", error)
            return {"status": "unhealthy", "database": "unreachable", "version": __version__}, 503
        return {"status": "healthy", "database": "ok", "version": __version__}

    @app.get("/api/openapi.yaml")
    def openapi_spec():
        """OpenAPI 3 description of every endpoint (open it in Swagger Editor or Postman)."""
        spec = resources.files("robotica").joinpath("openapi.yaml").read_text(encoding="utf-8")
        return Response(spec, mimetype="application/yaml")

    return app
