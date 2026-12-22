"""Events, sumo matches and line-follower timed runs."""

import re
from datetime import UTC, date, datetime, time

from flask import Blueprint, request

from robotica.db import get_db, object_id
from robotica.errors import ApiError, BusinessRule, NotFound
from robotica.http import json_body
from robotica.json_provider import to_api
from robotica.models import CATEGORIES, ROUNDS, EventIn, MatchIn, RunIn, require_category
from robotica.pagination import Page, bool_arg, paginated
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


def _date_arg(name: str) -> datetime | None:
    raw = request.args.get(name)
    if not raw:
        return None
    try:
        return _as_datetime(date.fromisoformat(raw))
    except ValueError:
        raise ApiError(f"O parâmetro '{name}' precisa ser uma data no formato AAAA-MM-DD.") from None


def _paged_aggregate(collection, query: dict, sort: dict, tail: list[dict], page: Page):
    """Run ``$match -> $sort -> $skip/$limit -> tail`` (lookups only touch the returned page)."""
    pipeline = [{"$match": query}, {"$sort": sort}, *page.stages(), *tail]
    return list(collection.aggregate(pipeline)), collection.count_documents(query)


@bp.get("")
def list_events():
    """Events, most recent first.

    Filters: ``city`` (case-insensitive substring) and ``from``/``to`` (ISO dates, applied to
    ``start_date``). Paging: ``limit``/``offset``.
    """
    query: dict = {}
    if city := request.args.get("city", "").strip():
        query["city"] = {"$regex": re.escape(city), "$options": "i"}
    start_range = {}
    if (since := _date_arg("from")) is not None:
        start_range["$gte"] = since
    if (until := _date_arg("to")) is not None:
        start_range["$lte"] = until
    if start_range:
        query["start_date"] = start_range

    page = Page.from_request()
    database = get_db()
    cursor = database.events.find(query).sort([("start_date", -1), ("_id", -1)]).skip(page.offset)
    if page.limit is not None:
        cursor = cursor.limit(page.limit)
    return paginated([_event_to_api(e) for e in cursor], database.events.count_documents(query), page)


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
def list_matches(event_id: str):
    """Matches in the order they were played, with both robot names resolved.

    Filters: ``category``, ``round`` and ``robot_id`` (either side). Paging: ``limit``/``offset``.
    """
    event = find_event(event_id)
    query: dict = {"event_id": event["_id"]}
    if category := request.args.get("category"):
        query["category"] = require_category(category)
    if round_name := request.args.get("round"):
        if round_name not in ROUNDS:
            raise ApiError("Informe uma fase válida.", {"allowed": list(ROUNDS)})
        query["round"] = round_name
    if robot_id := request.args.get("robot_id"):
        robot = find_robot(robot_id)["_id"]
        query["$or"] = [{"robot_a": robot}, {"robot_b": robot}]
    tail = [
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
    page = Page.from_request()
    rows, total = _paged_aggregate(get_db().matches, query, {"played_at": 1, "_id": 1}, tail, page)
    return paginated([to_api(m) for m in rows], total, page)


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
def list_runs(event_id: str):
    """Timed runs in the order they happened.

    Filters: ``robot_id`` and ``valid`` (``true``/``false``). Paging: ``limit``/``offset``.
    """
    event = find_event(event_id)
    query: dict = {"event_id": event["_id"]}
    if robot_id := request.args.get("robot_id"):
        query["robot_id"] = find_robot(robot_id)["_id"]
    if (valid := bool_arg("valid")) is not None:
        query["valid"] = valid
    tail = [
        {"$lookup": {"from": "robots", "localField": "robot_id", "foreignField": "_id", "as": "robot"}},
        {"$addFields": {"robot_name": {"$first": "$robot.name"}}},
        {"$project": {"robot": 0}},
    ]
    page = Page.from_request()
    rows, total = _paged_aggregate(get_db().runs, query, {"run_at": 1, "_id": 1}, tail, page)
    return paginated([to_api(r) for r in rows], total, page)
