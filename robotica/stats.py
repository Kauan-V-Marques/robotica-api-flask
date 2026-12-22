"""MongoDB aggregation pipelines behind the rankings and robot statistics."""

from bson import ObjectId

# Each match becomes two "sides" (one per robot) with rounds for and against.
_SIDES = [
    {
        "$project": {
            "sides": [
                {"robot": "$robot_a", "for": "$score_a", "against": "$score_b"},
                {"robot": "$robot_b", "for": "$score_b", "against": "$score_a"},
            ]
        }
    },
    {"$unwind": "$sides"},
    {"$replaceRoot": {"newRoot": "$sides"}},
]

_TOTALS = {
    "played": {"$sum": 1},
    "wins": {"$sum": {"$cond": [{"$gt": ["$for", "$against"]}, 1, 0]}},
    "draws": {"$sum": {"$cond": [{"$eq": ["$for", "$against"]}, 1, 0]}},
    "losses": {"$sum": {"$cond": [{"$lt": ["$for", "$against"]}, 1, 0]}},
    "rounds_for": {"$sum": "$for"},
    "rounds_against": {"$sum": "$against"},
}


def matches_ranking_pipeline(event_id: ObjectId, category: str) -> list[dict]:
    """Points table: win 3, draw 1. Tie-break by round difference, then wins."""
    return [
        {"$match": {"event_id": event_id, "category": category}},
        *_SIDES,
        {"$group": {"_id": "$robot", **_TOTALS}},
        {
            "$addFields": {
                "points": {"$add": [{"$multiply": ["$wins", 3]}, "$draws"]},
                "round_diff": {"$subtract": ["$rounds_for", "$rounds_against"]},
            }
        },
        {"$lookup": {"from": "robots", "localField": "_id", "foreignField": "_id", "as": "robot"}},
        {"$unwind": "$robot"},
        # $rank accepts a single sort key, so the tie-broken position is computed in assign_positions
        {"$sort": {"points": -1, "round_diff": -1, "wins": -1, "robot.name": 1}},
        {
            # $replaceWith keeps the field order written here
            "$replaceWith": {
                "robot_id": "$_id",
                "robot": "$robot.name",
                "team": "$robot.team",
                "points": "$points",
                "played": "$played",
                "wins": "$wins",
                "draws": "$draws",
                "losses": "$losses",
                "rounds_for": "$rounds_for",
                "rounds_against": "$rounds_against",
                "round_diff": "$round_diff",
            }
        },
    ]


TIEBREAK_KEYS = ("points", "round_diff", "wins")


def assign_positions(rows: list[dict], keys: tuple[str, ...] = TIEBREAK_KEYS) -> list[dict]:
    """Standard competition ranking: rows tied on every key share the position (1, 1, 3...)."""
    ranked: list[dict] = []
    previous = None
    for index, row in enumerate(rows, start=1):
        current = tuple(row[k] for k in keys)
        position = ranked[-1]["position"] if current == previous else index
        ranked.append({"position": position, **row})
        previous = current
    return ranked


def time_ranking_pipeline(event_id: ObjectId, category: str) -> list[dict]:
    """Line follower: each robot's best valid run counts; equal best times share the position."""
    return [
        {"$match": {"event_id": event_id, "category": category, "valid": True}},
        {
            "$group": {
                "_id": "$robot_id",
                "best_ms": {"$min": "$time_ms"},
                "average_ms": {"$avg": "$time_ms"},
                "valid_runs": {"$sum": 1},
            }
        },
        {"$lookup": {"from": "robots", "localField": "_id", "foreignField": "_id", "as": "robot"}},
        {"$unwind": "$robot"},
        {"$setWindowFields": {"sortBy": {"best_ms": 1}, "output": {"position": {"$rank": {}}}}},
        {"$sort": {"position": 1, "robot.name": 1}},
        {
            "$replaceWith": {
                "position": "$position",
                "robot_id": "$_id",
                "robot": "$robot.name",
                "team": "$robot.team",
                "best_ms": "$best_ms",
                "average_ms": {"$toInt": {"$round": ["$average_ms", 0]}},
                "valid_runs": "$valid_runs",
            }
        },
    ]


def robot_stats_pipeline(robot_id: ObjectId) -> list[dict]:
    """Career totals of one robot across every event."""
    return [
        {"$match": {"$or": [{"robot_a": robot_id}, {"robot_b": robot_id}]}},
        *_SIDES,
        {"$match": {"robot": robot_id}},
        {"$group": {"_id": "$robot", **_TOTALS}},
    ]


def team_leaderboard_pipeline(query: dict) -> list[dict]:
    """Points table aggregated by team: every robot of a team adds to the same row."""
    return [
        {"$match": query},
        *_SIDES,
        {"$lookup": {"from": "robots", "localField": "robot", "foreignField": "_id", "as": "info"}},
        {"$unwind": "$info"},
        {"$group": {"_id": "$info.team", "robots": {"$addToSet": "$robot"}, **_TOTALS}},
        {
            "$addFields": {
                "points": {"$add": [{"$multiply": ["$wins", 3]}, "$draws"]},
                "round_diff": {"$subtract": ["$rounds_for", "$rounds_against"]},
            }
        },
        {"$sort": {"points": -1, "round_diff": -1, "wins": -1, "_id": 1}},
        {
            "$replaceWith": {
                "team": "$_id",
                "robots": {"$size": "$robots"},
                "points": "$points",
                "played": "$played",
                "wins": "$wins",
                "draws": "$draws",
                "losses": "$losses",
                "rounds_for": "$rounds_for",
                "rounds_against": "$rounds_against",
                "round_diff": "$round_diff",
                "win_rate": {"$round": [{"$divide": ["$wins", "$played"]}, 3]},
            }
        },
    ]


def _is_shutout() -> dict:
    """A decisive match where the loser did not win a single round (2-0, 3-0...)."""
    return {
        "$and": [
            {"$ne": ["$score_a", "$score_b"]},
            {"$eq": [{"$min": ["$score_a", "$score_b"]}, 0]},
        ]
    }


def event_match_stats_pipeline(event_id: ObjectId) -> list[dict]:
    """Per-category match metrics plus a round-by-round breakdown, in one ``$facet`` pass."""
    total_rounds = {"$add": ["$score_a", "$score_b"]}
    return [
        {"$match": {"event_id": event_id}},
        {
            "$facet": {
                "summary": [
                    {
                        "$group": {
                            "_id": "$category",
                            "matches": {"$sum": 1},
                            "draws": {"$sum": {"$cond": [{"$eq": ["$score_a", "$score_b"]}, 1, 0]}},
                            "shutouts": {"$sum": {"$cond": [_is_shutout(), 1, 0]}},
                            "rounds": {"$sum": total_rounds},
                            "avg_rounds": {"$avg": total_rounds},
                            "robots_a": {"$addToSet": "$robot_a"},
                            "robots_b": {"$addToSet": "$robot_b"},
                            "first_match_at": {"$min": "$played_at"},
                            "last_match_at": {"$max": "$played_at"},
                        }
                    },
                    {
                        "$project": {
                            "matches": 1,
                            "draws": 1,
                            "shutouts": 1,
                            "rounds": 1,
                            "first_match_at": 1,
                            "last_match_at": 1,
                            "robots": {"$size": {"$setUnion": ["$robots_a", "$robots_b"]}},
                            "draw_rate": {"$round": [{"$divide": ["$draws", "$matches"]}, 3]},
                            "shutout_rate": {"$round": [{"$divide": ["$shutouts", "$matches"]}, 3]},
                            "avg_rounds_per_match": {"$round": ["$avg_rounds", 2]},
                        }
                    },
                ],
                "by_round": [
                    {"$group": {"_id": {"category": "$category", "round": "$round"}, "matches": {"$sum": 1}}},
                ],
            }
        },
    ]


def event_run_stats_pipeline(event_id: ObjectId) -> list[dict]:
    """Per-category distribution of valid lap times: best, mean, median, p90 and spread."""
    return [
        {"$match": {"event_id": event_id}},
        {
            "$group": {
                "_id": "$category",
                "runs": {"$sum": 1},
                "valid_runs": {"$sum": {"$cond": ["$valid", 1, 0]}},
                "robots": {"$addToSet": "$robot_id"},
                "times": {"$push": {"$cond": ["$valid", "$time_ms", "$$REMOVE"]}},
            }
        },
        {
            "$project": {
                "runs": 1,
                "valid_runs": 1,
                "robots": {"$size": "$robots"},
                "valid_rate": {"$round": [{"$divide": ["$valid_runs", "$runs"]}, 3]},
                "best_ms": {"$min": "$times"},
                "worst_ms": {"$max": "$times"},
                "mean_ms": {"$round": [{"$avg": "$times"}, 0]},
                # $median / $percentile need MongoDB 7.0+
                "median_ms": {"$median": {"input": "$times", "method": "approximate"}},
                "p90_ms": {
                    "$first": {"$percentile": {"input": "$times", "p": [0.9], "method": "approximate"}}
                },
                "stddev_ms": {"$round": [{"$stdDevPop": "$times"}, 1]},
            }
        },
    ]


def matches_export_pipeline(query: dict) -> list[dict]:
    """Flat, analysis-friendly match rows (one per match) with robot names and teams resolved."""
    return [
        {"$match": query},
        {"$sort": {"played_at": 1, "_id": 1}},
        {"$lookup": {"from": "robots", "localField": "robot_a", "foreignField": "_id", "as": "a"}},
        {"$lookup": {"from": "robots", "localField": "robot_b", "foreignField": "_id", "as": "b"}},
        {
            "$replaceWith": {
                "match_id": "$_id",
                "event_id": "$event_id",
                "category": "$category",
                "round": "$round",
                "played_at": "$played_at",
                "robot_a_id": "$robot_a",
                "robot_a": {"$first": "$a.name"},
                "team_a": {"$first": "$a.team"},
                "score_a": "$score_a",
                "robot_b_id": "$robot_b",
                "robot_b": {"$first": "$b.name"},
                "team_b": {"$first": "$b.team"},
                "score_b": "$score_b",
                "winner_id": "$winner",
                "winner": {
                    "$switch": {
                        "branches": [
                            {"case": {"$eq": ["$winner", "$robot_a"]}, "then": {"$first": "$a.name"}},
                            {"case": {"$eq": ["$winner", "$robot_b"]}, "then": {"$first": "$b.name"}},
                        ],
                        "default": None,
                    }
                },
            }
        },
    ]


def runs_export_pipeline(query: dict) -> list[dict]:
    """Flat timed-run rows with robot name and team."""
    return [
        {"$match": query},
        {"$sort": {"run_at": 1, "_id": 1}},
        {"$lookup": {"from": "robots", "localField": "robot_id", "foreignField": "_id", "as": "r"}},
        {
            "$replaceWith": {
                "run_id": "$_id",
                "event_id": "$event_id",
                "category": "$category",
                "run_at": "$run_at",
                "robot_id": "$robot_id",
                "robot": {"$first": "$r.name"},
                "team": {"$first": "$r.team"},
                "time_ms": "$time_ms",
                "valid": "$valid",
            }
        },
    ]
