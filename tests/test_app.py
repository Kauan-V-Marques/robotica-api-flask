"""Application-level behaviour: health check, error responses, request parsing and CORS."""

import pytest
from pymongo.errors import ServerSelectionTimeoutError

from robotica import _cors_origins, create_app, db


def test_health_reports_database_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json()["status"] == "healthy"
    assert response.get_json()["database"] == "ok"


def test_health_returns_503_when_database_is_down(client, monkeypatch):
    class DownDatabase:
        def command(self, *_args, **_kwargs):
            raise ServerSelectionTimeoutError("no servers available")

    monkeypatch.setattr(db, "get_db", lambda: DownDatabase())

    response = client.get("/health")

    assert response.status_code == 503
    assert response.get_json()["status"] == "unhealthy"


def test_database_errors_become_json_503(app):
    def broken():
        raise ServerSelectionTimeoutError("no servers available")

    app.add_url_rule("/api/_broken_db", view_func=broken)

    response = app.test_client().get("/api/_broken_db")

    assert response.status_code == 503
    assert response.is_json
    assert response.get_json()["status"] == 503


def test_unexpected_errors_become_json_500_without_traceback(app):
    def boom():
        raise RuntimeError("secret internals")

    app.add_url_rule("/api/_boom", view_func=boom)

    response = app.test_client().get("/api/_boom", headers={"X-Request-ID": "trace-boom-0001"})

    assert response.status_code == 500
    assert response.get_json() == {
        "error": "Erro interno do servidor.",
        "status": 500,
        "request_id": "trace-boom-0001",
    }


def test_unknown_route_and_method_return_json(client):
    not_found = client.get("/api/nao-existe")
    not_allowed = client.put("/api/robots")

    assert (not_found.status_code, not_found.get_json()["status"]) == (404, 404)
    assert (not_allowed.status_code, not_allowed.get_json()["status"]) == (405, 405)


def test_malformed_json_body_is_a_clear_400(client):
    response = client.post("/api/robots", data="{nome: 'x'", content_type="application/json")

    assert response.status_code == 400
    assert response.get_json()["error"] == "O corpo da requisição não é um JSON válido."


@pytest.mark.parametrize("payload", [[1, 2], "texto", 42])
def test_non_object_json_body_is_rejected(client, payload):
    response = client.post("/api/robots", json=payload)

    assert response.status_code == 400
    assert response.get_json()["error"] == "O corpo da requisição precisa ser um objeto JSON."


def test_empty_body_lists_the_missing_fields(client):
    response = client.post("/api/robots")

    fields = {d["field"] for d in response.get_json()["details"]}
    assert response.status_code == 400
    assert {"name", "team", "category", "weight_g"} <= fields


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("*", "*"),
        ("", "*"),
        ("https://a.dev", ["https://a.dev"]),
        (" https://a.dev , https://b.dev ,", ["https://a.dev", "https://b.dev"]),
    ],
)
def test_cors_origins_parsing(raw, expected):
    assert _cors_origins(raw) == expected


def test_cors_allows_only_configured_origin(mongo_uri):
    app = create_app({"TESTING": True, "MONGO_URI": mongo_uri, "CORS_ORIGINS": "https://painel.example"})
    client = app.test_client()

    allowed = client.get("/api/robots/categories", headers={"Origin": "https://painel.example"})
    other = client.get("/api/robots/categories", headers={"Origin": "https://evil.example"})
    app.extensions["mongo_client"].close()

    assert allowed.headers.get("Access-Control-Allow-Origin") == "https://painel.example"
    assert "Access-Control-Allow-Origin" not in other.headers


def test_cors_accepts_the_github_pages_dashboard(mongo_uri):
    """The value used in render.yaml: the Origin header of a GitHub Pages site has no path."""
    origin = "https://kauan-v-marques.github.io"
    app = create_app({"TESTING": True, "MONGO_URI": mongo_uri, "CORS_ORIGINS": origin})

    response = app.test_client().get("/api/events", headers={"Origin": origin})
    app.extensions["mongo_client"].close()

    assert response.headers.get("Access-Control-Allow-Origin") == origin
    assert "X-Total-Count" in response.headers.get("Access-Control-Expose-Headers", "")
