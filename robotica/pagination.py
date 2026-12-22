"""Offset pagination for the list endpoints.

Lists stay plain JSON arrays (backwards compatible with the dashboard); paging metadata travels in
headers, the same way the GitHub API does it:

- ``X-Total-Count``: number of records matching the filters, ignoring ``limit``/``offset``
- ``Link``: ``rel="next"`` / ``rel="prev"`` URLs when a ``limit`` is in effect
"""

from dataclasses import dataclass
from urllib.parse import urlencode

from flask import Response, jsonify, request

from robotica.errors import ApiError

MAX_LIMIT = 500


def int_arg(
    name: str, default: int | None = None, minimum: int = 0, maximum: int | None = None
) -> int | None:
    """Read an integer query-string argument, rejecting garbage and out-of-range values with a 400."""
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ApiError(f"O parâmetro '{name}' precisa ser um número inteiro.") from None
    if value < minimum or (maximum is not None and value > maximum):
        bounds = f"entre {minimum} e {maximum}" if maximum is not None else f"maior ou igual a {minimum}"
        raise ApiError(f"O parâmetro '{name}' precisa estar {bounds}.")
    return value


def bool_arg(name: str) -> bool | None:
    """Read ``true``/``false`` (also ``1``/``0``) from the query string; absent means ``None``."""
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    lowered = raw.strip().lower()
    if lowered in {"true", "1"}:
        return True
    if lowered in {"false", "0"}:
        return False
    raise ApiError(f"O parâmetro '{name}' precisa ser true ou false.")


@dataclass(frozen=True)
class Page:
    limit: int | None
    offset: int = 0

    @classmethod
    def from_request(cls) -> "Page":
        return cls(
            limit=int_arg("limit", minimum=1, maximum=MAX_LIMIT),
            offset=int_arg("offset", default=0, minimum=0),
        )

    def stages(self) -> list[dict]:
        """``$skip``/``$limit`` stages to append to an aggregation pipeline (after its ``$sort``)."""
        stages: list[dict] = []
        if self.offset:
            stages.append({"$skip": self.offset})
        if self.limit is not None:
            stages.append({"$limit": self.limit})
        return stages

    def links(self, total: int) -> list[str]:
        """RFC 8288 ``Link`` header values for the neighbouring pages."""
        if self.limit is None:
            return []
        links = []
        if self.offset + self.limit < total:
            links.append(f'<{_url_with(offset=self.offset + self.limit)}>; rel="next"')
        if self.offset > 0:
            links.append(f'<{_url_with(offset=max(self.offset - self.limit, 0))}>; rel="prev"')
        return links


def _url_with(**overrides) -> str:
    args = request.args.to_dict()
    args.update({k: str(v) for k, v in overrides.items()})
    return f"{request.base_url}?{urlencode(args)}"


def paginated(items: list, total: int, page: Page) -> Response:
    """JSON array response with the ``X-Total-Count`` and ``Link`` headers."""
    response = jsonify(items)
    response.headers["X-Total-Count"] = str(total)
    if links := page.links(total):
        response.headers["Link"] = ", ".join(links)
    return response
