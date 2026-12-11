"""Unit tests for the Pydantic input models (no database required)."""

from datetime import date

import pytest
from pydantic import ValidationError

from robotica.models import CATEGORIES, EventIn, MatchIn, RobotIn, RobotPatch, RunIn


def robot(**overrides):
    data = {"name": "Trovao", "team": "Equipe Alfa", "category": "sumo_500g", "weight_g": 480}
    return {**data, **overrides}


def test_valid_robot_strips_whitespace():
    model = RobotIn(**robot(name="  Trovao  "))

    assert model.name == "Trovao"


@pytest.mark.parametrize("category", list(CATEGORIES))
def test_robot_at_exact_weight_limit_is_accepted(category):
    limit = CATEGORIES[category]["max_weight_g"]

    assert RobotIn(**robot(category=category, weight_g=limit)).weight_g == limit


def test_robot_above_weight_limit_is_rejected():
    with pytest.raises(ValidationError, match="limite da categoria"):
        RobotIn(**robot(category="sumo_100g", weight_g=101))


@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "drone"},
        {"weight_g": 0},
        {"name": "A"},
        {"team": " "},
        {"color": "red"},
    ],
)
def test_invalid_robot_fields_are_rejected(overrides):
    with pytest.raises(ValidationError):
        RobotIn(**robot(**overrides))


def test_robot_patch_allows_partial_update():
    patch = RobotPatch(weight_g=300)

    assert patch.model_dump(exclude_none=True) == {"weight_g": 300}


def test_robot_patch_cannot_change_category():
    with pytest.raises(ValidationError):
        RobotPatch(category="sumo_3kg")


def test_event_dates_must_be_in_order():
    EventIn(name="Copa Sorocaba", city="Sorocaba", start_date=date(2026, 5, 1), end_date=date(2026, 5, 1))

    with pytest.raises(ValidationError, match="data final"):
        EventIn(name="Copa Sorocaba", city="Sorocaba", start_date=date(2026, 5, 2), end_date=date(2026, 5, 1))


def test_match_defaults_to_qualifying_round():
    assert MatchIn(robot_a="a", robot_b="b", score_a=2, score_b=1).round == "classificatoria"


def test_robot_cannot_face_itself():
    with pytest.raises(ValidationError, match="ele mesmo"):
        MatchIn(robot_a="a", robot_b="a", score_a=2, score_b=0)


@pytest.mark.parametrize("score", [-1, 4])
def test_match_score_out_of_range_is_rejected(score):
    with pytest.raises(ValidationError):
        MatchIn(robot_a="a", robot_b="b", score_a=score, score_b=0)


def test_run_is_valid_by_default():
    assert RunIn(robot_id="a", time_ms=12_345).valid is True


@pytest.mark.parametrize("time_ms", [0, 600_001])
def test_run_time_out_of_range_is_rejected(time_ms):
    with pytest.raises(ValidationError):
        RunIn(robot_id="a", time_ms=time_ms)
