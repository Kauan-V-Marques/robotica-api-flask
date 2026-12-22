"""Pagination headers and the filters of the list endpoints."""

import pytest


def _names(response) -> list[str]:
    return [item["name"] for item in response.get_json()]


def test_robots_are_paginated_with_total_and_links(client, make_robot):
    for index in range(5):
        make_robot(name=f"Robo {index}")

    first = client.get("/api/robots?limit=2")
    middle = client.get("/api/robots?limit=2&offset=2")
    last = client.get("/api/robots?limit=2&offset=4")

    assert _names(first) == ["Robo 0", "Robo 1"]
    assert _names(middle) == ["Robo 2", "Robo 3"]
    assert _names(last) == ["Robo 4"]
    assert first.headers["X-Total-Count"] == "5"
    assert first.headers["Link"] == '<http://localhost/api/robots?limit=2&offset=2>; rel="next"'
    assert 'rel="next"' in middle.headers["Link"] and 'rel="prev"' in middle.headers["Link"]
    assert last.headers["Link"] == '<http://localhost/api/robots?limit=2&offset=2>; rel="prev"'


def test_without_limit_everything_comes_back_and_there_is_no_link(client, make_robot):
    make_robot()
    make_robot()

    response = client.get("/api/robots")

    assert len(response.get_json()) == 2
    assert response.headers["X-Total-Count"] == "2"
    assert "Link" not in response.headers


@pytest.mark.parametrize("query", ["limit=0", "limit=501", "limit=abc", "offset=-1"])
def test_invalid_paging_parameters_are_400(client, query):
    response = client.get(f"/api/robots?{query}")

    assert response.status_code == 400
    assert "parâmetro" in response.get_json()["error"]


def test_robot_search_matches_name_or_team_case_insensitively(client, make_robot):
    make_robot(name="Tornado", team="Equipe Alfa")
    make_robot(name="Muralha", team="Equipe Delta")
    make_robot(name="Faisca", team="Alfa Junior")

    assert _names(client.get("/api/robots?q=tor")) == ["Tornado"]
    assert sorted(_names(client.get("/api/robots?q=ALFA"))) == ["Faisca", "Tornado"]
    # Regex metacharacters are escaped, not interpreted
    assert client.get("/api/robots?q=.*").get_json() == []


def test_events_filter_by_city_and_start_date(client):
    for name, city, start in [
        ("Copa Sorocaba", "Sorocaba, SP", "2026-03-01"),
        ("Copa Campinas", "Campinas, SP", "2026-06-01"),
        ("Copa Sorocaba II", "Sorocaba, SP", "2026-09-01"),
    ]:
        body = {"name": name, "city": city, "start_date": start, "end_date": start}
        assert client.post("/api/events", json=body).status_code == 201

    assert _names(client.get("/api/events?city=soro")) == ["Copa Sorocaba II", "Copa Sorocaba"]
    assert _names(client.get("/api/events?from=2026-05-01")) == ["Copa Sorocaba II", "Copa Campinas"]
    assert _names(client.get("/api/events?from=2026-05-01&to=2026-06-30")) == ["Copa Campinas"]
    paged = client.get("/api/events?limit=1&offset=1")
    assert _names(paged) == ["Copa Campinas"]
    assert paged.headers["X-Total-Count"] == "3"


def test_events_reject_malformed_dates(client):
    response = client.get("/api/events?from=01/05/2026")

    assert response.status_code == 400
    assert "AAAA-MM-DD" in response.get_json()["error"]


def test_matches_filter_by_round_and_robot_and_paginate(client, event, make_robot, play):
    a, b, c = make_robot(name="Alfa"), make_robot(name="Beta"), make_robot(name="Gama")
    play(a, b, 2, 0)
    play(b, c, 2, 1)
    final = play(a, c, 1, 2, "final")
    url = f"/api/events/{event['id']}/matches"

    finals = client.get(f"{url}?round=final").get_json()
    with_a = client.get(f"{url}?robot_id={a['id']}").get_json()
    page = client.get(f"{url}?limit=1&offset=2")

    assert [m["id"] for m in finals] == [final["id"]]
    assert {(m["robot_a_name"], m["robot_b_name"]) for m in with_a} == {("Alfa", "Beta"), ("Alfa", "Gama")}
    assert [m["id"] for m in page.get_json()] == [final["id"]]
    assert page.headers["X-Total-Count"] == "3"
    assert page.get_json()[0]["robot_b_name"] == "Gama"  # lookups still run on the page


def test_matches_reject_unknown_round(client, event):
    response = client.get(f"/api/events/{event['id']}/matches?round=repescagem")

    assert response.status_code == 400
    assert "final" in response.get_json()["details"]["allowed"]


def test_runs_filter_by_validity(client, event, make_robot):
    robot = make_robot("seguidor_de_linha")
    for time_ms, valid in [(18_000, True), (15_000, False), (17_500, True)]:
        client.post(
            f"/api/events/{event['id']}/runs",
            json={"robot_id": robot["id"], "time_ms": time_ms, "valid": valid},
        )
    url = f"/api/events/{event['id']}/runs"

    assert [r["time_ms"] for r in client.get(f"{url}?valid=true").get_json()] == [18_000, 17_500]
    assert [r["time_ms"] for r in client.get(f"{url}?valid=0").get_json()] == [15_000]
    assert client.get(f"{url}?valid=talvez").status_code == 400
    assert client.get(f"{url}?limit=2").headers["X-Total-Count"] == "3"
