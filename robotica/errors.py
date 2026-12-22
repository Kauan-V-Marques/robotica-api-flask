"""Domain errors and standardized JSON error responses.

Every error body has the same shape::

    {"error": "<message>", "status": <http status>, "details": <optional>, "request_id": "<id>"}

``request_id`` echoes the ``X-Request-ID`` header so a user can quote it when reporting a problem.
"""

import logging
from typing import Any

from flask import Flask, Response, g, jsonify, request
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.exceptions import HTTPException

log = logging.getLogger("robotica.errors")


class ApiError(Exception):
    """Base class for errors that map straight to an HTTP response (400 by default)."""

    status = 400

    def __init__(self, message: str, details: Any = None):
        super().__init__(message)
        self.message = message
        self.details = details


class NotFound(ApiError):
    status = 404


class Conflict(ApiError):
    status = 409


class BusinessRule(ApiError):
    """The payload is well formed but breaks a competition rule."""

    status = 422


def _body(message: str, status: int, details: Any = None) -> tuple[Response, int]:
    body: dict[str, Any] = {"error": message, "status": status}
    if details is not None:
        body["details"] = details
    if request_id := g.get("request_id"):
        body["request_id"] = request_id
    return jsonify(body), status


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ApiError)
    def api_error(error: ApiError):
        return _body(error.message, error.status, error.details)

    @app.errorhandler(ValidationError)
    def validation_error(error: ValidationError):
        details = [
            {"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]}
            for e in error.errors(include_url=False)
        ]
        return _body("Dados inválidos.", 400, details)

    @app.errorhandler(DuplicateKeyError)
    def duplicate(_error: DuplicateKeyError):
        return _body("Já existe um registro com esses dados.", 409)

    @app.errorhandler(PyMongoError)
    def database_error(error: PyMongoError):
        # Connection lost, server selection timeout, etc.: the client may retry later
        log.error(
            "database error on %s %s (request_id=%s): %s",
            request.method,
            request.path,
            g.get("request_id"),
            error,
        )
        return _body("Banco de dados indisponível no momento.", 503)

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException):
        return _body(error.description or error.name, error.code or 500)

    @app.errorhandler(Exception)
    def unexpected(error: Exception):
        # Never leak a stack trace (or Flask's HTML page) to the client
        log.exception(
            "unhandled error on %s %s (request_id=%s)",
            request.method,
            request.path,
            g.get("request_id"),
            exc_info=error,
        )
        return _body("Erro interno do servidor.", 500)
