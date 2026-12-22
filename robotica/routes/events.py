"""Events, sumo matches and line-follower timed runs."""

from datetime import UTC, date, datetime, time

from flask import Blueprint, request

from robotica.db import get_db, object_id
from robotica.errors import BusinessRule, NotFound
from robotica.http import json_body
from robotica.json_provider import to_api
from robotica.models import CATEGORIES, EventIn, MatchIn, RunIn, require_category
from robotica.routes.robots import find_robot

bp = Blueprint("events", __name__, url_prefix="/api/events")


def _as_datetime(value: date) -> datetime:
    # BSON has no "date" type: dates are stored as midnight UTC
    return datetime.combine(value, time.min, tzinfo=UTC)


def _event_to_api(event: dict) -> dict:
    result = to_api(event)
    result["start_date"] = event["start_date"].date().isoformat()
    result["end_date"] = event["end_date"].date().isoformat()
    return result


def find_event(event_id: str) -> dict:
    """Load an event by id or raise 404 (malformed ids included)."""
    event = get_db().events.find_one({"_id": object_id(event_id, "Evento")})
    if event is None:
        raise NotFound(f"Evento {event_id} não encontrado.")
    return event


@bp.get("")
def list_events() -> list[dict]:
    """Events, most recent first."""
    return [_event_to_api(e) for e in get_db().events.find().sort("start_date", -1)]


@bp.post("")
def create_event():
    """Create an event; ``end_date`` cannot be before ``start_date``."""
    data = EventIn.model_validate(json_body())
    document = {
        "name": data.name,
        "city": data.city,
        "start_date": _as_datetime(data.start_date),
        "end_date": _as_datetime(data.end_date),
    }
    result = get_db().events.insert_one(document)
    return _event_to_api({"_id": result.inserted_id, **document}), 201


@bp.get("/<event_id>")
def get_event(event_id: str) -> dict:
    """Event details plus how many matches/runs each category already has."""
    event = find_event(event_id)
    database = get_db()
    summary = {}
    for code, info in CATEGORIES.items():
        collection = database.matches if info["mode"] == "partidas" else database.runs
        count = collection.count_documents({"event_id": event["_id"], "category": code})
        if count:
            summary[code] = {"name": info["name"], "mode": info["mode"], "records": count}
    return {**_event_to_api(event), "categories": summary}


@bp.post("/<event_id>/matches")
def create_match(event_id: str):
    """Record a sumo match; both robots must share a match-based category."""
    event = find_event(event_id)
    data = MatchIn.model_validate(json_body())
    robot_a, robot_b = find_robot(data.robot_a), find_robot(data.robot_b)

    if robot_a["category"] != robot_b["category"]:
        raise BusinessRule("Os robôs precisam ser da mesma categoria.")
    category = robot_a["category"]
    if CATEGORIES[category]["mode"] != "partidas":
        raise BusinessRule(f"A categoria {category} é disputada por tempo, não por partidas.")

    winner = None
    if data.score_a != data.score_b:
        winner = robot_a["_id"] if data.score_a > data.score_b else robot_b["_id"]

    document = {
        "event_id": event["_id"],
        "category": category,
        "round": data.round,
        "robot_a": robot_a["_id"],
        "robot_b": robot_b["_id"],
        "score_a": data.score_a,
        "score_b": data.score_b,
        "winner": winner,
        "played_at": datetime.now(UTC),
    }
    result = get_db().matches.insert_one(document)
    return to_api({"_id": result.inserted_id, **document}), 201


@bp.get("/<event_id>/matches")
def list_matches(event_id: str) -> list[dict]:
    """Matches in the order they were played, with both robot names resolved."""
    event = find_event(event_id)
    query = {"event_id": event["_id"]}
    if category := request.args.get("category"):
        query["category"] = require_category(category)
    pipeline = [
        {"$match": query},
        {"$sort": {"played_at": 1, "_id": 1}},
        {"$lookup": {"from": "robots", "localField": "robot_a", "foreignField": "_id", "as": "a"}},
        {"$lookup": {"from": "robots", "localField": "robot_b", "foreignField": "_id", "as": "b"}},
        {
            "$addFields": {
                "robot_a_name": {"$first": "$a.name"},
                "robot_b_name": {"$first": "$b.name"},
            }
        },
        {"$project": {"a": 0, "b": 0}},
    ]
    return [to_api(m) for m in get_db().matches.aggregate(pipeline)]


@bp.post("/<event_id>/runs")
def create_run(event_id: str):
    """Record a timed run for a robot of a time-based category (line follower)."""
    event = find_event(event_id)
    data = RunIn.model_validate(json_body())
    robot = find_robot(data.robot_id)
    if CATEGORIES[robot["category"]]["mode"] != "tempo":
        raise BusinessRule(f"A categoria {robot['category']} é disputada em partidas, não por tempo.")

    document = {
        "event_id": event["_id"],
        "category": robot["category"],
        "robot_id": robot["_id"],
        "time_ms": data.time_ms,
        "valid": data.valid,
        "run_at": datetime.now(UTC),
    }
    result = get_db().runs.insert_one(document)
    return to_api({"_id": result.inserted_id, **document}), 201


@bp.get("/<event_id>/runs")
def list_runs(event_id: str) -> list[dict]:
    """Timed runs in the order they happened, optionally filtered by ``robot_id``."""
    event = find_event(event_id)
    query: dict = {"event_id": event["_id"]}
    if robot_id := request.args.get("robot_id"):
        query["robot_id"] = find_robot(robot_id)["_id"]
    pipeline = [
        {"$match": query},
        {"$sort": {"run_at": 1, "_id": 1}},
        {"$lookup": {"from": "robots", "localField": "robot_id", "foreignField": "_id", "as": "robot"}},
        {"$addFields": {"robot_name": {"$first": "$robot.name"}}},
        {"$project": {"robot": 0}},
    ]
    return [to_api(r) for r in get_db().runs.aggregate(pipeline)]
