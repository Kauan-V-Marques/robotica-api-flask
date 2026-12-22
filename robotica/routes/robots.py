"""Robot registry and career statistics."""

import re
from datetime import UTC, datetime

from flask import Blueprint, request
from pymongo import ReturnDocument

from robotica.db import get_db, object_id
from robotica.errors import BusinessRule, NotFound
from robotica.http import json_body
from robotica.json_provider import to_api
from robotica.models import CATEGORIES, RobotIn, RobotPatch, require_category
from robotica.pagination import Page, paginated
from robotica.stats import robot_stats_pipeline

bp = Blueprint("robots", __name__, url_prefix="/api/robots")

EMPTY_STATS = {"played": 0, "wins": 0, "draws": 0, "losses": 0, "rounds_for": 0, "rounds_against": 0}


def find_robot(robot_id: str) -> dict:
    """Load a robot by id or raise 404 (malformed ids included)."""
    robot = get_db().robots.find_one({"_id": object_id(robot_id, "Robô")})
    if robot is None:
        raise NotFound(f"Robô {robot_id} não encontrado.")
    return robot


def check_weight(category: str, weight_g: int) -> None:
    """Reject a weight above the category limit (422, used by PATCH)."""
    limit = CATEGORIES[category]["max_weight_g"]
    if weight_g > limit:
        raise BusinessRule(f"Peso acima do limite da categoria ({limit} g).")


@bp.get("")
def list_robots():
    """List robots sorted by team and name.

    Filters: ``category``, ``team`` (exact) and ``q`` (case-insensitive search in name or team).
    Paging: ``limit``/``offset``, with ``X-Total-Count`` and ``Link`` response headers.
    """
    query: dict = {}
    if category := request.args.get("category"):
        query["category"] = require_category(category)
    if team := request.args.get("team"):
        query["team"] = team.strip()
    if search := request.args.get("q", "").strip():
        pattern = {"$regex": re.escape(search), "$options": "i"}
        query["$or"] = [{"name": pattern}, {"team": pattern}]

    page = Page.from_request()
    database = get_db()
    cursor = database.robots.find(query).sort([("team", 1), ("name", 1)]).skip(page.offset)
    if page.limit is not None:
        cursor = cursor.limit(page.limit)
    return paginated([to_api(r) for r in cursor], database.robots.count_documents(query), page)


@bp.get("/categories")
def list_categories() -> list[dict]:
    """Categories with their weight limit and competition mode."""
    return [{"code": code, **info} for code, info in CATEGORIES.items()]


@bp.post("")
def create_robot():
    """Register a robot; the (team, name) pair is unique."""
    data = RobotIn.model_validate(json_body())
    document = {**data.model_dump(), "created_at": datetime.now(UTC)}
    result = get_db().robots.insert_one(document)
    return to_api({"_id": result.inserted_id, **document}), 201


@bp.get("/<robot_id>")
def get_robot(robot_id: str) -> dict:
    return to_api(find_robot(robot_id))


@bp.patch("/<robot_id>")
def update_robot(robot_id: str) -> dict:
    """Rename a robot or change its weight; the category cannot change after registration."""
    robot = find_robot(robot_id)
    changes = RobotPatch.model_validate(json_body()).model_dump(exclude_none=True)
    if "weight_g" in changes:
        check_weight(robot["category"], changes["weight_g"])
    if not changes:
        return to_api(robot)

    updated = get_db().robots.find_one_and_update(
        {"_id": robot["_id"]}, {"$set": changes}, return_document=ReturnDocument.AFTER
    )
    return to_api(updated)


@bp.delete("/<robot_id>")
def delete_robot(robot_id: str):
    """Delete a robot that has no matches or timed runs (history is never orphaned)."""
    robot = find_robot(robot_id)
    database = get_db()
    has_history = database.matches.find_one(
        {"$or": [{"robot_a": robot["_id"]}, {"robot_b": robot["_id"]}]}
    ) or database.runs.find_one({"robot_id": robot["_id"]})
    if has_history:
        raise BusinessRule("Robô já tem partidas ou tomadas de tempo registradas e não pode ser excluído.")
    database.robots.delete_one({"_id": robot["_id"]})
    return "", 204


@bp.get("/<robot_id>/stats")
def robot_stats(robot_id: str) -> dict:
    """Career totals across every event; ``win_rate`` is ``null`` before the first match."""
    robot = find_robot(robot_id)
    aggregated = next(get_db().matches.aggregate(robot_stats_pipeline(robot["_id"])), None) or {}
    aggregated.pop("_id", None)
    stats = {**EMPTY_STATS, **aggregated}
    stats["win_rate"] = round(stats["wins"] / stats["played"], 3) if stats["played"] else None
    return {"robot": to_api(robot), "stats": stats}
