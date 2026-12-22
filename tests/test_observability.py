"""Request ids, access logs and the Prometheus endpoint."""

import logging
import re

from pymongo.errors import ServerSelectionTimeoutError

from robotica import db
from robotica.observability import Metrics


def test_every_response_gets_a_request_id(client):
    response = client.get("/health")

    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


def test_a_sane_incoming_request_id_is_propagated(client):
    response = client.get("/api/robots/categories", headers={"X-Request-ID": "dashboard-1234abcd"})

    assert response.headers["X-Request-ID"] == "dashboard-1234abcd"


def test_a_malicious_incoming_request_id_is_replaced(client):
    response = client.get("/health", headers={"X-Request-ID": "<script>alert(1)</script>"})

    assert "script" not in response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


def test_error_bodies_carry_the_request_id(client):
    response = client.get("/api/robots/nao-existe", headers={"X-Request-ID": "support-ticket-42"})

    assert response.status_code == 404
    assert response.get_json()["request_id"] == "support-ticket-42"


def test_access_log_line_per_request(client, caplog):
    with caplog.at_level(logging.INFO, logger="robotica.access"):
        client.get("/api/robots", headers={"X-Request-ID": "log-check-0001"})

    line = next(r.getMessage() for r in caplog.records if r.name == "robotica.access")
    assert "method=GET path=/api/robots status=200" in line
    assert "request_id=log-check-0001" in line


def test_cors_exposes_the_paging_and_tracing_headers(client):
    response = client.get("/api/robots", headers={"Origin": "https://example.com"})

    exposed = {h.strip() for h in response.headers["Access-Control-Expose-Headers"].split(",")}
    assert {"X-Total-Count", "Link", "X-Request-ID"} <= exposed


def test_metrics_endpoint_counts_requests_by_route_template(client, make_robot):
    robot = make_robot()
    client.get(f"/api/robots/{robot['id']}")
    client.get("/api/robots/64b7f0f0f0f0f0f0f0f0f0f0")
    client.get("/nao-existe")

    response = client.get("/metrics")
    text = response.get_data(as_text=True)

    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert 'http_requests_total{method="GET",endpoint="/api/robots/<robot_id>",status="200"} 1' in text
    assert 'http_requests_total{method="GET",endpoint="/api/robots/<robot_id>",status="404"} 1' in text
    assert 'http_requests_total{method="POST",endpoint="/api/robots",status="201"} 1' in text
    assert 'endpoint="unmatched",status="404"' in text
    assert (
        'http_request_duration_seconds_bucket{method="GET",endpoint="/api/robots/<robot_id>",le="+Inf"} 2'
        in text
    )
    assert "robotica_database_up 1" in text
    assert 'robotica_documents{collection="robots"} 1' in text
    assert 'robotica_info{version="' in text


def test_metrics_report_database_down(client, monkeypatch):
    class DownDatabase:
        def __getitem__(self, _name):
            raise ServerSelectionTimeoutError("no servers available")

    monkeypatch.setattr(db, "get_db", lambda: DownDatabase())

    text = client.get("/metrics").get_data(as_text=True)

    assert "robotica_database_up 0" in text
    assert "robotica_documents" not in text


def test_histogram_buckets_are_cumulative():
    metrics = Metrics()
    metrics.observe("GET", "/x", 200, 0.003)
    metrics.observe("GET", "/x", 200, 0.2)
    metrics.observe("GET", "/x", 500, 9.0)

    text = metrics.render("test", None)

    assert 'http_request_duration_seconds_bucket{method="GET",endpoint="/x",le="0.005"} 1' in text
    assert 'http_request_duration_seconds_bucket{method="GET",endpoint="/x",le="0.25"} 2' in text
    assert 'http_request_duration_seconds_bucket{method="GET",endpoint="/x",le="5.0"} 2' in text
    assert 'http_request_duration_seconds_bucket{method="GET",endpoint="/x",le="+Inf"} 3' in text
    assert 'http_request_duration_seconds_count{method="GET",endpoint="/x"} 3' in text
    assert 'http_requests_total{method="GET",endpoint="/x",status="500"} 1' in text
