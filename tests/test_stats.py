from bson import ObjectId

from robotica.stats import (
    TIEBREAK_KEYS,
    assign_positions,
    matches_ranking_pipeline,
    robot_stats_pipeline,
    time_ranking_pipeline,
)


def row(name, points, diff, wins):
    return {"robot": name, "points": points, "round_diff": diff, "wins": wins}


def test_positions_follow_order_when_there_is_no_tie():
    rows = [row("A", 6, 3, 2), row("B", 4, 1, 1), row("C", 0, -4, 0)]

    assert [r["position"] for r in assign_positions(rows)] == [1, 2, 3]


def test_full_tie_shares_position_and_skips_the_next():
    rows = [row("A", 4, 2, 1), row("B", 4, 2, 1), row("C", 1, -4, 0)]

    assert [r["position"] for r in assign_positions(rows)] == [1, 1, 3]


def test_partial_tie_is_broken_by_next_criterion():
    rows = [row("A", 4, 2, 1), row("B", 4, 1, 1)]

    assert [r["position"] for r in assign_positions(rows)] == [1, 2]


def test_position_is_the_first_field():
    ranked = assign_positions([row("A", 3, 1, 1)])

    assert next(iter(ranked[0])) == "position"


def stage(pipeline, name):
    return next(s[name] for s in pipeline if name in s)


def test_matches_pipeline_filters_event_and_category_first():
    event_id = ObjectId()

    pipeline = matches_ranking_pipeline(event_id, "sumo_500g")

    assert pipeline[0] == {"$match": {"event_id": event_id, "category": "sumo_500g"}}


def test_matches_pipeline_sorts_by_tiebreak_criteria():
    sort = stage(matches_ranking_pipeline(ObjectId(), "sumo_3kg"), "$sort")

    assert list(sort)[: len(TIEBREAK_KEYS)] == list(TIEBREAK_KEYS)
    assert all(sort[k] == -1 for k in TIEBREAK_KEYS)


def test_time_pipeline_ignores_invalid_runs():
    first = time_ranking_pipeline(ObjectId(), "seguidor_de_linha")[0]["$match"]

    assert first["valid"] is True


def test_time_pipeline_ranks_by_best_lap_ascending():
    window = stage(time_ranking_pipeline(ObjectId(), "seguidor_de_linha"), "$setWindowFields")

    assert window["sortBy"] == {"best_ms": 1}


def test_robot_stats_pipeline_keeps_only_the_requested_robot_side():
    robot_id = ObjectId()

    pipeline = robot_stats_pipeline(robot_id)
    matches = [s["$match"] for s in pipeline if "$match" in s]

    assert matches[0] == {"$or": [{"robot_a": robot_id}, {"robot_b": robot_id}]}
    assert matches[-1] == {"robot": robot_id}
