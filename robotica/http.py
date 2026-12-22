"""Request helpers shared by the blueprints."""

from typing import Any

from flask import request

from robotica.errors import ApiError


def json_body() -> dict[str, Any]:
    """Return the request body as a JSON object.

    A missing body is treated as ``{}`` so Pydantic reports the missing fields,
    while malformed JSON or a non-object payload (list, string...) gets a clear 400
    instead of a confusing list of "field required" errors.
    """
    if not request.get_data(cache=True):
        return {}
    data = request.get_json(force=True, silent=True)
    if data is None:
        raise ApiError("O corpo da requisição não é um JSON válido.")
    if not isinstance(data, dict):
        raise ApiError("O corpo da requisição precisa ser um objeto JSON.")
    return data
