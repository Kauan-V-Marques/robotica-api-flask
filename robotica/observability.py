"""Request correlation ids, access logs and Prometheus metrics.

- Every response carries ``X-Request-ID``: the caller's value when it is a sane token (so a request
  can be traced across the dashboard, a proxy and this API), otherwise a fresh UUID.
- One access log line per request (``robotica.access`` logger) in ``key=value`` form, easy to parse
  with Loki, CloudWatch Insights or ``grep``.
- ``GET /metrics`` exposes request counters, a latency histogram and collection sizes in the
  Prometheus text format, without extra dependencies. Counters live in the worker process: with
  several gunicorn workers each scrape sees one worker, which is the usual trade-off for a small API.
"""

import logging
import re
import threading
import time
import uuid
from collections import defaultdict

from flask import Flask, Response, current_app, g, request
from pymongo.errors import PyMongoError

log = logging.getLogger("robotica.access")

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")

# Seconds; covers fast cached reads up to slow aggregations on a cold database
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
COLLECTIONS = ("robots", "events", "matches", "runs")


class Metrics:
    """Thread-safe counters and histograms (gunicorn may run threaded workers)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self.bucket_counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0] * len(BUCKETS))
        self.duration_sum: dict[tuple[str, str], float] = defaultdict(float)
        self.duration_count: dict[tuple[str, str], int] = defaultdict(int)

    def observe(self, method: str, endpoint: str, status: int, seconds: float) -> None:
        key = (method, endpoint)
        with self._lock:
            self.requests[(method, endpoint, status)] += 1
            self.duration_sum[key] += seconds
            self.duration_count[key] += 1
            counts = self.bucket_counts[key]
            for index, bound in enumerate(BUCKETS):
                if seconds <= bound:
                    counts[index] += 1

    def render(self, version: str, documents: dict[str, int] | None) -> str:
        lines = [
            "# HELP robotica_info Build information.",
            "# TYPE robotica_info gauge",
            f'robotica_info{{version="{version}"}} 1',
            "# HELP http_requests_total HTTP requests by method, route template and status.",
            "# TYPE http_requests_total counter",
        ]
        with self._lock:
            for (method, endpoint, status), count in sorted(self.requests.items()):
                labels = f'method="{method}",endpoint="{endpoint}",status="{status}"'
                lines.append(f"http_requests_total{{{labels}}} {count}")
            lines += [
                "# HELP http_request_duration_seconds Request latency by method and route template.",
                "# TYPE http_request_duration_seconds histogram",
            ]
            for (method, endpoint), counts in sorted(self.bucket_counts.items()):
                labels = f'method="{method}",endpoint="{endpoint}"'
                for bound, count in zip(BUCKETS, counts, strict=True):
                    lines.append(f'http_request_duration_seconds_bucket{{{labels},le="{bound}"}} {count}')
                total = self.duration_count[(method, endpoint)]
                lines.append(f'http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {total}')
                seconds = self.duration_sum[(method, endpoint)]
                lines.append(f"http_request_duration_seconds_sum{{{labels}}} {seconds:.6f}")
                lines.append(f"http_request_duration_seconds_count{{{labels}}} {total}")

        lines += [
            "# HELP robotica_database_up 1 when MongoDB answered the last scrape.",
            "# TYPE robotica_database_up gauge",
            f"robotica_database_up {0 if documents is None else 1}",
        ]
        if documents is not None:
            lines += [
                "# HELP robotica_documents Estimated number of documents per collection.",
                "# TYPE robotica_documents gauge",
            ]
            lines += [f'robotica_documents{{collection="{name}"}} {n}' for name, n in documents.items()]
        return "\n".join(lines) + "\n"


def _document_counts() -> dict[str, int] | None:
    from robotica.db import get_db

    try:
        database = get_db()
        return {name: database[name].estimated_document_count() for name in COLLECTIONS}
    except PyMongoError:
        return None


def init_app(app: Flask, version: str) -> None:
    metrics = Metrics()
    app.extensions["metrics"] = metrics

    @app.before_request
    def start_request() -> None:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        g.request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        g.started_at = time.perf_counter()

    @app.after_request
    def finish_request(response: Response) -> Response:
        elapsed = time.perf_counter() - g.get("started_at", time.perf_counter())
        # Route template, never the raw path: ids in the URL would explode the label cardinality
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        metrics.observe(request.method, endpoint, response.status_code, elapsed)
        response.headers[REQUEST_ID_HEADER] = g.get("request_id", "")
        log.info(
            "method=%s path=%s status=%s duration_ms=%.1f request_id=%s",
            request.method,
            request.path,
            response.status_code,
            elapsed * 1000,
            g.get("request_id"),
        )
        return response

    @app.get("/metrics")
    def prometheus_metrics():
        """Prometheus scrape endpoint (text exposition format 0.0.4)."""
        body = current_app.extensions["metrics"].render(version, _document_counts())
        return Response(body, mimetype="text/plain; version=0.0.4")
