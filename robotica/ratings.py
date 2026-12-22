"""Elo ratings for match-based categories.

A points table only compares robots inside one event; Elo carries strength across events and
weights each result by the opponent's level (beating the favourite is worth more than beating the
weakest robot). Pure Python, no database access, so it is unit-tested in isolation.

Standard formulas: expected score ``E_a = 1 / (1 + 10 ** ((R_b - R_a) / 400))`` and update
``R_a' = R_a + K * (S_a - E_a)`` with ``S_a`` = 1 (win), 0.5 (draw) or 0 (loss).
"""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field
from typing import Any

INITIAL_RATING = 1500.0
K_FACTOR = 32.0


@dataclass(frozen=True)
class MatchResult:
    robot_a: Hashable
    robot_b: Hashable
    score_a: int
    score_b: int
    match_id: Any = None
    played_at: Any = None


@dataclass
class RatingState:
    rating: float = INITIAL_RATING
    peak: float = INITIAL_RATING
    played: int = 0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    last_delta: float = 0.0
    history: list[dict] = field(default_factory=list)


def expected_score(rating_a: float, rating_b: float) -> float:
    """Probability-like expected score of A against B."""
    return 1.0 / (1.0 + 10 ** ((rating_b - rating_a) / 400.0))


def _outcome(score_a: int, score_b: int) -> float:
    if score_a > score_b:
        return 1.0
    if score_a < score_b:
        return 0.0
    return 0.5


def compute_ratings(
    matches: Iterable[MatchResult],
    k: float = K_FACTOR,
    initial: float = INITIAL_RATING,
    track: Hashable | None = None,
) -> dict[Hashable, RatingState]:
    """Replay ``matches`` in the given (chronological) order and return each robot's state.

    ``track`` keeps a per-match history for that robot only (used by the rating-history endpoint),
    so ranking every robot does not pay for history it never returns.
    """
    states: dict[Hashable, RatingState] = {}
    for match in matches:
        a = states.setdefault(match.robot_a, RatingState(rating=initial, peak=initial))
        b = states.setdefault(match.robot_b, RatingState(rating=initial, peak=initial))
        result_a = _outcome(match.score_a, match.score_b)
        expected_a = expected_score(a.rating, b.rating)
        delta = k * (result_a - expected_a)  # zero-sum: B moves by -delta

        for robot, state, own_delta, result, opponent, opponent_state in (
            (match.robot_a, a, delta, result_a, match.robot_b, b),
            (match.robot_b, b, -delta, 1.0 - result_a, match.robot_a, a),
        ):
            before = state.rating
            if robot == track:
                state.history.append(
                    {
                        "match_id": match.match_id,
                        "played_at": match.played_at,
                        "opponent_id": opponent,
                        "opponent_rating": round(opponent_state.rating, 1),
                        "result": {1.0: "win", 0.5: "draw", 0.0: "loss"}[result],
                        "rating_before": round(before, 1),
                        "rating_after": round(before + own_delta, 1),
                        "delta": round(own_delta, 1),
                    }
                )
            state.rating = before + own_delta
            state.peak = max(state.peak, state.rating)
            state.last_delta = own_delta
            state.played += 1
            if result == 1.0:
                state.wins += 1
            elif result == 0.5:
                state.draws += 1
            else:
                state.losses += 1
    return states
