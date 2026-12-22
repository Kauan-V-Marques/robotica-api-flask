"""Standings of one category in an event."""

from flask import Blueprint, request

from robotica.db import get_db
from robotica.models import CATEGORIES, require_category
from robotica.routes.events import find_event
from robotica.stats import assign_positions, matches_ranking_pipeline, time_ranking_pipeline

bp = Blueprint("ranking", __name__, url_prefix="/api/events")


def compute_ranking(event: dict, category: str) -> list[dict]:
    """Ranking rows of ``category`` in ``event`` (shared by the JSON endpoint and the exports)."""
    database = get_db()
    if CATEGORIES[category]["mode"] == "partidas":
        return assign_positions(
            list(database.matches.aggregate(matches_ranking_pipeline(event["_id"], category)))
        )
    return list(database.runs.aggregate(time_ranking_pipeline(event["_id"], category)))


@bp.get("/<event_id>/ranking")
def ranking(event_id: str) -> dict:
    """Points table (match categories) or best-lap table (time categories)."""
    event = find_event(event_id)
    category = require_category(request.args.get("category", ""))
    return {
        "event": {"id": event["_id"], "name": event["name"]},
        "category": {"code": category, **CATEGORIES[category]},
        "ranking": compute_ranking(event, category),
    }
