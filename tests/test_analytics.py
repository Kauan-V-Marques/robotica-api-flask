"""Event statistics, team leaderboard, Elo ratings and head-to-head records."""

import pytest


def _runs(client, event, robot, times):
    for time_ms, valid in times:
        response = client.post(
            f"/api/events/{event['id']}/runs",
            json={"robot_id": robot["id"], "time_ms": time_ms, "valid": valid},
        )
        assert response.status_code == 201


def test_event_stats_for_match_and_time_categories(client, event, make_robot, play):
    a, b, c = make_robot(), make_robot(), make_robot()
    play(a, b, 2, 0)  # shutout
    play(b, c, 1, 1)  # draw
    play(a, c, 2, 1, "final")
    line_a = make_robot("seguidor_de_linha")
    line_b = make_robot("seguidor_de_linha")
    _runs(client, event, line_a, [(18_000, True), (17_000, True), (15_000, False)])
    _runs(client, event, line_b, [(20_000, True)])

    stats = client.get(f"/api/events/{event['id']}/stats").get_json()

    assert stats["totals"] == {"matches": 3, "runs": 4, "categories": 2}
    sumo = stats["categories"]["sumo_3kg"]
    assert sumo["mode"] == "partidas"
    assert (sumo["matches"], sumo["draws"], sumo["shutouts"], sumo["robots"]) == (3, 1, 1, 3)
    assert sumo["draw_rate"] == pytest.approx(0.333)
    assert sumo["avg_rounds_per_match"] == pytest.approx(2.33)
    assert sumo["by_round"] == {"classificatoria": 2, "final": 1}
    assert sumo["first_match_at"] <= sumo["last_match_at"]

    line = stats["categories"]["seguidor_de_linha"]
    assert (line["runs"], line["valid_runs"], line["robots"], line["valid_rate"]) == (4, 3, 2, 0.75)
    assert (line["best_ms"], line["worst_ms"], line["mean_ms"]) == (17_000, 20_000, 18_333)
    assert line["median_ms"] == pytest.approx(18_000)
    assert line["p90_ms"] == pytest.approx(20_000)
    assert line["stddev_ms"] == pytest.approx(1247.2, abs=0.1)


def test_event_stats_of_an_empty_event(client, event):
    stats = client.get(f"/api/events/{event['id']}/stats").get_json()

    assert stats["totals"] == {"matches": 0, "runs": 0, "categories": 0}
    assert stats["categories"] == {}


def test_event_stats_when_no_run_is_valid(client, event, make_robot):
    _runs(client, event, make_robot("seguidor_de_linha"), [(15_000, False)])

    line = client.get(f"/api/events/{event['id']}/stats").get_json()["categories"]["seguidor_de_linha"]

    assert (line["valid_runs"], line["best_ms"], line["median_ms"]) == (0, None, None)


def test_team_leaderboard_adds_up_every_robot_of_a_team(client, event, make_robot, play):
    alfa_1 = make_robot(name="A1", team="Equipe Alfa")
    alfa_2 = make_robot(name="A2", team="Equipe Alfa")
    beta = make_robot(name="B1", team="Equipe Beta")
    gama = make_robot("sumo_500g", name="G1", team="Equipe Gama")
    gama_2 = make_robot("sumo_500g", name="G2", team="Equipe Gama")
    play(alfa_1, beta, 2, 0)
    play(alfa_2, beta, 1, 1)
    play(gama, gama_2, 2, 1)

    board = client.get("/api/teams/leaderboard").get_json()["leaderboard"]
    only_3kg = client.get("/api/teams/leaderboard?category=sumo_3kg").get_json()

    assert [(r["position"], r["team"], r["points"], r["robots"]) for r in board] == [
        (1, "Equipe Alfa", 4, 2),
        (2, "Equipe Gama", 3, 2),
        (3, "Equipe Beta", 1, 1),
    ]
    assert board[0]["win_rate"] == 0.5
    assert only_3kg["category"] == "sumo_3kg"
    assert [r["team"] for r in only_3kg["leaderboard"]] == ["Equipe Alfa", "Equipe Beta"]


def test_team_leaderboard_scoped_to_an_event(client, event, make_robot, play):
    other = client.post(
        "/api/events",
        json={"name": "Outra Copa", "city": "Itu", "start_date": "2026-12-01", "end_date": "2026-12-01"},
    ).get_json()
    a, b = make_robot(team="Equipe Alfa"), make_robot(team="Equipe Beta")
    play(a, b, 2, 0)
    client.post(
        f"/api/events/{other['id']}/matches",
        json={"robot_a": a["id"], "robot_b": b["id"], "score_a": 0, "score_b": 2},
    )

    scoped = client.get(f"/api/teams/leaderboard?event_id={event['id']}").get_json()

    assert scoped["event"]["name"] == "Torneio de Teste"
    assert [(r["team"], r["points"]) for r in scoped["leaderboard"]] == [
        ("Equipe Alfa", 3),
        ("Equipe Beta", 0),
    ]


def test_team_leaderboard_rejects_time_categories(client):
    response = client.get("/api/teams/leaderboard?category=seguidor_de_linha")

    assert response.status_code == 422


def test_ratings_rank_robots_by_elo(client, event, make_robot, play):
    tornado, muralha, bigorna = (
        make_robot(name="Tornado"),
        make_robot(name="Muralha"),
        make_robot(name="Bigorna"),
    )
    play(tornado, muralha, 2, 0)
    play(tornado, bigorna, 2, 1)
    play(muralha, bigorna, 2, 1)

    body = client.get("/api/ratings?category=sumo_3kg").get_json()

    rows = body["ratings"]
    assert [r["robot"] for r in rows] == ["Tornado", "Muralha", "Bigorna"]
    assert [r["position"] for r in rows] == [1, 2, 3]
    assert rows[0]["rating"] > 1500 > rows[2]["rating"]
    assert sum(r["rating"] for r in rows) == pytest.approx(4500, abs=0.2)
    assert (rows[0]["played"], rows[0]["wins"], rows[0]["peak"]) == (2, 2, rows[0]["rating"])
    assert body["category"]["code"] == "sumo_3kg" and body["event"] is None


def test_ratings_scoped_to_an_event_and_category_errors(client, event, make_robot, play):
    a, b = make_robot(), make_robot()
    play(a, b, 2, 0)

    scoped = client.get(f"/api/ratings?category=sumo_3kg&event_id={event['id']}").get_json()

    assert scoped["event"]["id"] == event["id"]
    assert len(scoped["ratings"]) == 2
    assert client.get("/api/ratings").status_code == 400
    assert client.get("/api/ratings?category=seguidor_de_linha").status_code == 422
    assert client.get("/api/ratings?category=sumo_100g").get_json()["ratings"] == []


def test_rating_history_follows_each_match(client, event, make_robot, play):
    a, b, c = make_robot(name="Alfa"), make_robot(name="Beta"), make_robot(name="Gama")
    play(a, b, 2, 0)
    play(b, c, 2, 0)  # does not involve A
    play(c, a, 2, 1)

    body = client.get(f"/api/robots/{a['id']}/rating-history").get_json()

    assert [(h["opponent"], h["result"]) for h in body["history"]] == [("Beta", "win"), ("Gama", "loss")]
    assert body["history"][0]["rating_before"] == 1500
    assert body["history"][1]["rating_before"] == body["history"][0]["rating_after"]
    assert body["rating"] == body["history"][-1]["rating_after"]


def test_rating_history_edge_cases(client, make_robot):
    rookie = make_robot()
    line = make_robot("seguidor_de_linha")

    body = client.get(f"/api/robots/{rookie['id']}/rating-history").get_json()

    assert (body["robot"]["id"], body["rating"], body["history"]) == (rookie["id"], None, [])
    assert client.get(f"/api/robots/{line['id']}/rating-history").status_code == 422


def test_head_to_head_record_from_the_first_robot_point_of_view(client, event, make_robot, play):
    a, b, c = make_robot(name="Alfa"), make_robot(name="Beta"), make_robot(name="Gama")
    play(a, b, 2, 1)
    play(b, a, 2, 0, "final")
    play(a, b, 1, 1)
    play(a, c, 2, 0)  # another opponent: ignored

    body = client.get(f"/api/robots/{a['id']}/head-to-head/{b['id']}").get_json()

    assert body["record"] == {
        "played": 3,
        "wins": 1,
        "draws": 1,
        "losses": 1,
        "rounds_for": 3,
        "rounds_against": 4,
    }
    assert [(m["score"], m["result"], m["round"]) for m in body["matches"]] == [
        ("2-1", "win", "classificatoria"),
        ("0-2", "loss", "final"),
        ("1-1", "draw", "classificatoria"),
    ]
    assert body["matches"][0]["event"] == "Torneio de Teste"
    assert body["opponent"]["name"] == "Beta"


def test_head_to_head_errors(client, make_robot):
    robot = make_robot()

    assert client.get(f"/api/robots/{robot['id']}/head-to-head/{robot['id']}").status_code == 400
    assert client.get(f"/api/robots/{robot['id']}/head-to-head/64b7f0f0f0f0f0f0f0f0f0f0").status_code == 404


def test_analytics_on_the_sample_competition(app, client):
    app.test_cli_runner().invoke(args=["seed"])
    event_id = client.get("/api/events").get_json()[0]["id"]

    stats = client.get(f"/api/events/{event_id}/stats").get_json()
    ratings = client.get("/api/ratings?category=sumo_3kg").get_json()["ratings"]
    teams = client.get(f"/api/teams/leaderboard?event_id={event_id}").get_json()["leaderboard"]

    assert stats["totals"] == {"matches": 10, "runs": 8, "categories": 3}
    assert stats["categories"]["sumo_3kg"]["by_round"] == {"classificatoria": 6, "final": 1}
    assert ratings[0]["robot"] == "Muralha"  # won the final
    assert {row["team"] for row in teams} == {"Equipe Alfa", "Equipe Beta", "Equipe Gama", "Equipe Delta"}
