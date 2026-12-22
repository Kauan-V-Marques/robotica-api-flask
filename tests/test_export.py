"""CSV/Parquet serialization (unit) and the export endpoint (integration)."""

import io
from datetime import UTC, datetime

import pyarrow.parquet as pq
import pytest
from bson import ObjectId

from robotica import export
from robotica.errors import ApiError

SCHEMA = {"id": "string", "when": "timestamp", "time_ms": "int", "valid": "bool", "note": "string"}
ROWS = [
    {"id": ObjectId("64b7f0f0f0f0f0f0f0f0f0f0"), "when": datetime(2026, 11, 14, 9, 0, tzinfo=UTC),
     "time_ms": 17_620, "valid": True, "note": "Equipe Gama", "ignored": "x"},
    {"id": ObjectId("64b7f0f0f0f0f0f0f0f0f0f1"), "when": datetime(2026, 11, 14, 9, 10, tzinfo=UTC),
     "time_ms": 19_870, "valid": False, "note": None},
]  # fmt: skip


def test_csv_has_bom_header_in_schema_order_and_blank_nulls():
    text = export.to_csv(ROWS, SCHEMA).decode("utf-8")

    assert text.startswith("\ufeff")
    lines = text.lstrip("\ufeff").splitlines()
    assert lines[0] == "id,when,time_ms,valid,note"
    assert lines[1] == "64b7f0f0f0f0f0f0f0f0f0f0,2026-11-14T09:00:00+00:00,17620,True,Equipe Gama"
    assert lines[2].endswith(",19870,False,")


def test_parquet_keeps_column_types():
    table = pq.read_table(io.BytesIO(export.to_parquet(ROWS, SCHEMA)))

    assert table.column_names == list(SCHEMA)
    assert str(table.schema.field("time_ms").type) == "int64"
    assert str(table.schema.field("valid").type) == "bool"
    assert str(table.schema.field("when").type) == "timestamp[us, tz=UTC]"
    assert table.column("note").to_pylist() == ["Equipe Gama", None]


def test_empty_parquet_still_has_the_schema():
    table = pq.read_table(io.BytesIO(export.to_parquet([], SCHEMA)))

    assert table.num_rows == 0
    assert table.column_names == list(SCHEMA)


def test_unknown_format_is_rejected():
    with pytest.raises(ApiError) as error:
        export.render(ROWS, SCHEMA, "xlsx")

    assert error.value.details == {"allowed": ["csv", "parquet"]}


# --- endpoint ---------------------------------------------------------------------------------


def _csv_rows(response) -> list[list[str]]:
    return [line.split(",") for line in response.get_data(as_text=True).lstrip("\ufeff").splitlines()]


def test_export_matches_as_csv(client, event, make_robot, play):
    a = make_robot(name="Tornado", team="Equipe Alfa")
    b = make_robot(name="Muralha", team="Equipe Delta")
    play(a, b, 2, 1)
    play(a, b, 1, 1)

    response = client.get(f"/api/events/{event['id']}/export/matches")

    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.headers["X-Row-Count"] == "2"
    assert response.headers["Content-Disposition"].startswith(f'attachment; filename="matches_{event["id"]}')
    header, first, draw = _csv_rows(response)
    row = dict(zip(header, first, strict=True))
    assert (row["robot_a"], row["team_a"], row["score_a"], row["winner"]) == (
        "Tornado",
        "Equipe Alfa",
        "2",
        "Tornado",
    )
    assert dict(zip(header, draw, strict=True))["winner"] == ""


def test_export_runs_as_parquet_filtered_by_category(client, event, make_robot):
    robot = make_robot("seguidor_de_linha", name="Cometa")
    for time_ms, valid in [(18_000, True), (16_000, False)]:
        client.post(
            f"/api/events/{event['id']}/runs",
            json={"robot_id": robot["id"], "time_ms": time_ms, "valid": valid},
        )

    response = client.get(f"/api/events/{event['id']}/export/runs?format=parquet&category=seguidor_de_linha")

    assert response.status_code == 200
    assert response.mimetype == "application/vnd.apache.parquet"
    table = pq.read_table(io.BytesIO(response.get_data()))
    assert table.column("time_ms").to_pylist() == [18_000, 16_000]
    assert table.column("valid").to_pylist() == [True, False]
    assert table.column("robot").to_pylist() == ["Cometa", "Cometa"]


def test_export_ranking_uses_the_category_columns(client, event, make_robot, play):
    a, b = make_robot(name="Alfa"), make_robot(name="Beta")
    play(a, b, 2, 0)

    response = client.get(f"/api/events/{event['id']}/export/ranking?category=sumo_3kg")

    header, first, second = _csv_rows(response)
    assert header[:5] == ["position", "robot_id", "robot", "team", "points"]
    assert (first[0], first[2], first[4]) == ("1", "Alfa", "3")
    assert (second[0], second[2]) == ("2", "Beta")


def test_export_time_ranking(client, event, make_robot):
    robot = make_robot("seguidor_de_linha", name="Raio")
    client.post(f"/api/events/{event['id']}/runs", json={"robot_id": robot["id"], "time_ms": 17_000})

    response = client.get(
        f"/api/events/{event['id']}/export/ranking?category=seguidor_de_linha&format=parquet"
    )

    table = pq.read_table(io.BytesIO(response.get_data()))
    assert table.column_names == list(export.TIME_RANKING_SCHEMA)
    assert table.column("best_ms").to_pylist() == [17_000]


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("export/ranking", "Informe a categoria do ranking."),
        ("export/robots", "Conjunto de dados inválido."),
        ("export/matches?format=xlsx", "Formato de exportação inválido."),
        ("export/matches?category=voador", "Informe uma categoria válida."),
    ],
)
def test_export_rejects_bad_requests(client, event, path, message):
    response = client.get(f"/api/events/{event['id']}/{path}")

    assert response.status_code == 400
    assert response.get_json()["error"] == message


def test_export_of_unknown_event_is_404(client):
    assert client.get("/api/events/64b7f0f0f0f0f0f0f0f0f0f0/export/matches").status_code == 404
