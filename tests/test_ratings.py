"""Elo rating engine (pure Python, no database)."""

import pytest

from robotica.ratings import INITIAL_RATING, MatchResult, compute_ratings, expected_score


def test_expected_scores_are_complementary_and_favour_the_stronger_robot():
    assert expected_score(1500, 1500) == pytest.approx(0.5)
    assert expected_score(1700, 1500) + expected_score(1500, 1700) == pytest.approx(1.0)
    # 400 points of difference -> 10:1 odds
    assert expected_score(1900, 1500) == pytest.approx(10 / 11)


def test_win_between_equals_moves_half_of_k_and_is_zero_sum():
    states = compute_ratings([MatchResult("a", "b", 2, 0)])

    assert states["a"].rating == pytest.approx(1516.0)
    assert states["b"].rating == pytest.approx(1484.0)
    assert states["a"].rating + states["b"].rating == pytest.approx(2 * INITIAL_RATING)
    assert (states["a"].wins, states["b"].losses) == (1, 1)


def test_draw_between_equals_changes_nothing_but_counts_the_match():
    states = compute_ratings([MatchResult("a", "b", 1, 1)])

    assert states["a"].rating == pytest.approx(INITIAL_RATING)
    assert (states["a"].draws, states["b"].draws, states["a"].played) == (1, 1, 1)


def test_upset_is_worth_more_than_an_expected_win():
    history = [MatchResult("fav", "x", 2, 0), MatchResult("fav", "y", 2, 0)]
    favourite_beats_new = compute_ratings([*history, MatchResult("fav", "new", 2, 0)])
    new_beats_favourite = compute_ratings([*history, MatchResult("fav", "new", 0, 2)])

    gain_expected = favourite_beats_new["fav"].last_delta
    gain_upset = new_beats_favourite["new"].last_delta
    assert gain_upset > gain_expected > 0


def test_peak_keeps_the_highest_rating_reached():
    states = compute_ratings([MatchResult("a", "b", 2, 0), MatchResult("a", "b", 0, 2)])

    assert states["a"].peak == pytest.approx(1516.0)
    assert states["a"].rating < states["a"].peak


def test_history_is_recorded_only_for_the_tracked_robot():
    matches = [MatchResult("a", "b", 2, 1, match_id=1), MatchResult("b", "c", 0, 2, match_id=2)]

    states = compute_ratings(matches, track="b")

    assert states["a"].history == [] and states["c"].history == []
    assert [(h["match_id"], h["result"], h["opponent_id"]) for h in states["b"].history] == [
        (1, "loss", "a"),
        (2, "loss", "c"),
    ]
    first = states["b"].history[0]
    assert first["rating_after"] == pytest.approx(first["rating_before"] + first["delta"])


def test_custom_k_factor_and_initial_rating():
    states = compute_ratings([MatchResult("a", "b", 3, 0)], k=10, initial=1000)

    assert states["a"].rating == pytest.approx(1005.0)
