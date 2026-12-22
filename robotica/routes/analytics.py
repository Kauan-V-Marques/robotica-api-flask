"""Analytics on top of the raw records: event statistics, team leaderboard, Elo ratings,
head-to-head records and CSV/Parquet exports."""

from datetime import UTC, datetime

from flask import Blueprint, Response, request

from robotica import export
from robotica.db import get_db
from robotica.errors import ApiError, BusinessRule
from robotica.json_provider import to_api
from robotica.models import CATEGORIES, require_category
from robotica.ratings import MatchResult, compute_ratings
from robotica.routes.events import find_event
from robotica.routes.ranking import compute_ranking
from robotica.routes.robots import find_robot
from robotica.stats import (
    assign_positions,
    event_match_stats_pipeline,
    event_run_stats_pipeline,
    matches_export_pipeline,
    runs_export_pipeline,
    team_leaderboard_pipeline,
)

bp = Blueprint("analytics", __name__)

ROUND_ORDER = ("classificatoria", "oitavas", "quartas", "semifinal", "final")


def _match_category(value: str) -> str:
    category = require_category(value)
    if CATEGORIES[category]["mode"] != "partidas":
        raise BusinessRule(f"A categoria {category} é disputada por tempo e não tem partidas.")
    return category


@bp.get("/api/events/<event_id>/stats")
def event_stats(event_id: str) -> dict:
    """Descriptive statistics of an event, per category.

    Match categories: matches, draws/shutouts and their rates, average rounds per match, robots
    involved, first/last match and a per-round breakdown. Time categories: run counts, valid-run
    rate and the distribution of valid lap times (best, worst, mean, median, p90, std deviation).
    """
    event = find_event(event_id)
    database = get_db()

    facets = next(database.matches.aggregate(event_match_stats_pipeline(event["_id"])))
    by_round: dict[str, dict[str, int]] = {}
    for row in facets["by_round"]:
        by_round.setdefault(row["_id"]["category"], {})[row["_id"]["round"]] = row["matches"]

    categories: dict[str, dict] = {}
    for row in facets["summary"]:
        code = row.pop("_id")
        rounds = by_round.get(code, {})
        row["by_round"] = {name: rounds[name] for name in ROUND_ORDER if name in rounds}
        categories[code] = {"name": CATEGORIES[code]["name"], "mode": "partidas", **row}
    for row in database.runs.aggregate(event_run_stats_pipeline(event["_id"])):
        code = row.pop("_id")
        categories[code] = {"name": CATEGORIES[code]["name"], "mode": "tempo", **row}

    ordered = {code: categories[code] for code in CATEGORIES if code in categories}
    return {
        "event": {"id": event["_id"], "name": event["name"]},
        "totals": {
            "matches": sum(c.get("matches", 0) for c in ordered.values()),
            "runs": sum(c.get("runs", 0) for c in ordered.values()),
            "categories": len(ordered),
        },
        "categories": ordered,
    }


@bp.get("/api/teams/leaderboard")
def team_leaderboard() -> dict:
    """Teams ranked by the points their robots earned (3 per win, 1 per draw).

    Optional filters: ``event_id`` (one event instead of every event) and ``category``.
    """
    query: dict = {}
    scope: dict = {"event": None, "category": None}
    if event_id := request.args.get("event_id"):
        event = find_event(event_id)
        query["event_id"] = event["_id"]
        scope["event"] = {"id": event["_id"], "name": event["name"]}
    if category := request.args.get("category"):
        query["category"] = _match_category(category)
        scope["category"] = category
    rows = list(get_db().matches.aggregate(team_leaderboard_pipeline(query)))
    return {**scope, "leaderboard": assign_positions(rows)}


def _category_matches(category: str, event_id=None) -> list[dict]:
    query: dict = {"category": category}
    if event_id is not None:
        query["event_id"] = event_id
    projection = {"robot_a": 1, "robot_b": 1, "score_a": 1, "score_b": 1, "played_at": 1}
    return list(get_db().matches.find(query, projection).sort([("played_at", 1), ("_id", 1)]))


def _results(matches: list[dict]) -> list[MatchResult]:
    return [
        MatchResult(m["robot_a"], m["robot_b"], m["score_a"], m["score_b"], m["_id"], m["played_at"])
        for m in matches
    ]


@bp.get("/api/ratings")
def ratings() -> dict:
    """Elo ratings of a match category, replaying every match in chronological order.

    ``category`` is required (ratings are not comparable across weight classes); ``event_id``
    restricts the replay to one event. Everyone starts at 1500 with K = 32.
    """
    category = _match_category(request.args.get("category", ""))
    event = find_event(request.args["event_id"]) if request.args.get("event_id") else None
    states = compute_ratings(_results(_category_matches(category, event["_id"] if event else None)))

    robots = {r["_id"]: r for r in get_db().robots.find({"_id": {"$in": list(states)}})}
    rows = [
        {
            "robot_id": robot_id,
            "robot": robots[robot_id]["name"],
            "team": robots[robot_id]["team"],
            "rating": round(state.rating, 1),
            "peak": round(state.peak, 1),
            "played": state.played,
            "wins": state.wins,
            "draws": state.draws,
            "losses": state.losses,
            "last_delta": round(state.last_delta, 1),
        }
        for robot_id, state in states.items()
        if robot_id in robots
    ]
    rows.sort(key=lambda row: (-row["rating"], row["robot"]))
    return {
        "category": {"code": category, **CATEGORIES[category]},
        "event": {"id": event["_id"], "name": event["name"]} if event else None,
        "ratings": assign_positions(rows, ("rating",)),
    }


@bp.get("/api/robots/<robot_id>/rating-history")
def rating_history(robot_id: str) -> dict:
    """Rating before/after each match of one robot (ready for a line chart)."""
    robot = find_robot(robot_id)
    category = robot["category"]
    if CATEGORIES[category]["mode"] != "partidas":
        raise BusinessRule(f"A categoria {category} é disputada por tempo e não tem rating Elo.")

    states = compute_ratings(_results(_category_matches(category)), track=robot["_id"])
    state = states.get(robot["_id"])
    history = state.history if state else []
    names = {
        r["_id"]: r["name"]
        for r in get_db().robots.find({"_id": {"$in": [h["opponent_id"] for h in history]}}, {"name": 1})
    }
    for entry in history:
        entry["opponent"] = names.get(entry["opponent_id"])
    return {
        "robot": to_api(robot),
        "rating": round(state.rating, 1) if state else None,
        "history": history,
    }


@bp.get("/api/robots/<robot_id>/head-to-head/<opponent_id>")
def head_to_head(robot_id: str, opponent_id: str) -> dict:
    """Every match between two robots, with the record from the first robot's point of view."""
    robot, opponent = find_robot(robot_id), find_robot(opponent_id)
    if robot["_id"] == opponent["_id"]:
        raise ApiError("Informe dois robôs diferentes.")

    pair = [robot["_id"], opponent["_id"]]
    pipeline = [
        {"$match": {"robot_a": {"$in": pair}, "robot_b": {"$in": pair}}},
        {"$sort": {"played_at": 1, "_id": 1}},
        {"$lookup": {"from": "events", "localField": "event_id", "foreignField": "_id", "as": "event"}},
    ]
    record = {"played": 0, "wins": 0, "draws": 0, "losses": 0, "rounds_for": 0, "rounds_against": 0}
    matches = []
    for match in get_db().matches.aggregate(pipeline):
        mine, theirs = (
            (match["score_a"], match["score_b"])
            if match["robot_a"] == robot["_id"]
            else (match["score_b"], match["score_a"])
        )
        result = "win" if mine > theirs else "loss" if mine < theirs else "draw"
        record["played"] += 1
        record[{"win": "wins", "draw": "draws", "loss": "losses"}[result]] += 1
        record["rounds_for"] += mine
        record["rounds_against"] += theirs
        matches.append(
            {
                "match_id": match["_id"],
                "event_id": match["event_id"],
                "event": match["event"][0]["name"] if match["event"] else None,
                "round": match["round"],
                "score": f"{mine}-{theirs}",
                "result": result,
                "played_at": match["played_at"],
            }
        )
    return {"robot": to_api(robot), "opponent": to_api(opponent), "record": record, "matches": matches}


@bp.get("/api/events/<event_id>/export/<dataset>")
def export_dataset(event_id: str, dataset: str) -> Response:
    """Download ``matches``, ``runs`` or ``ranking`` as CSV (default) or Parquet (``format=parquet``).

    ``category`` filters matches/runs and is required for ``ranking``.
    """
    event = find_event(event_id)
    fmt = request.args.get("format", "csv").lower()
    category = request.args.get("category")
    query: dict = {"event_id": event["_id"]}
    if category:
        query["category"] = require_category(category)

    database = get_db()
    if dataset == "matches":
        rows, schema = list(database.matches.aggregate(matches_export_pipeline(query))), export.MATCHES_SCHEMA
    elif dataset == "runs":
        rows, schema = list(database.runs.aggregate(runs_export_pipeline(query))), export.RUNS_SCHEMA
    elif dataset == "ranking":
        if not category:
            raise ApiError("Informe a categoria do ranking.", {"allowed": list(CATEGORIES)})
        rows = compute_ranking(event, category)
        schema = (
            export.MATCH_RANKING_SCHEMA
            if CATEGORIES[category]["mode"] == "partidas"
            else export.TIME_RANKING_SCHEMA
        )
    else:
        raise ApiError("Conjunto de dados inválido.", {"allowed": ["matches", "runs", "ranking"]})

    payload, mimetype, extension = export.render(rows, schema, fmt)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    suffix = f"_{category}" if category else ""
    filename = f"{dataset}_{event['_id']}{suffix}_{stamp}.{extension}"
    return Response(
        payload,
        content_type=mimetype,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Row-Count": str(len(rows))},
    )
