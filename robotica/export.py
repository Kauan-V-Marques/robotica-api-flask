"""Tabular exports (CSV and Apache Parquet) for spreadsheets, BI tools and notebooks.

Each dataset declares its columns and their types once; CSV uses the names, Parquet also uses the
types so the file opens in pandas / DuckDB / Power BI with proper integer, boolean and timestamp
columns instead of strings. ``pyarrow`` is an optional dependency (the ``export`` extra).
"""

import csv
import io
from datetime import date, datetime
from typing import Any

from bson import ObjectId

from robotica.errors import ApiError

# column name -> logical type
Schema = dict[str, str]

MATCHES_SCHEMA: Schema = {
    "match_id": "string",
    "event_id": "string",
    "category": "string",
    "round": "string",
    "played_at": "timestamp",
    "robot_a_id": "string",
    "robot_a": "string",
    "team_a": "string",
    "score_a": "int",
    "robot_b_id": "string",
    "robot_b": "string",
    "team_b": "string",
    "score_b": "int",
    "winner_id": "string",
    "winner": "string",
}

RUNS_SCHEMA: Schema = {
    "run_id": "string",
    "event_id": "string",
    "category": "string",
    "run_at": "timestamp",
    "robot_id": "string",
    "robot": "string",
    "team": "string",
    "time_ms": "int",
    "valid": "bool",
}

MATCH_RANKING_SCHEMA: Schema = {
    "position": "int",
    "robot_id": "string",
    "robot": "string",
    "team": "string",
    "points": "int",
    "played": "int",
    "wins": "int",
    "draws": "int",
    "losses": "int",
    "rounds_for": "int",
    "rounds_against": "int",
    "round_diff": "int",
}

TIME_RANKING_SCHEMA: Schema = {
    "position": "int",
    "robot_id": "string",
    "robot": "string",
    "team": "string",
    "best_ms": "int",
    "average_ms": "int",
    "valid_runs": "int",
}

FORMATS = {
    "csv": ("text/csv; charset=utf-8", "csv"),
    "parquet": ("application/vnd.apache.parquet", "parquet"),
}


def _plain(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    return value


def normalize(rows: list[dict], schema: Schema) -> list[dict]:
    """Keep only the schema columns, in order, with ObjectIds turned into strings."""
    return [{column: _plain(row.get(column)) for column in schema} for row in rows]


def to_csv(rows: list[dict], schema: Schema) -> bytes:
    """UTF-8 CSV with a BOM, so Excel shows accented team names correctly."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(schema), lineterminator="\n")
    writer.writeheader()
    for row in normalize(rows, schema):
        writer.writerow(
            {
                k: v.isoformat() if isinstance(v, datetime | date) else ("" if v is None else v)
                for k, v in row.items()
            }
        )
    return buffer.getvalue().encode("utf-8-sig")


def to_parquet(rows: list[dict], schema: Schema) -> bytes:
    """Typed Parquet file (snappy-compressed); timestamps are UTC with microsecond precision."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:  # pragma: no cover - exercised only when the extra is not installed
        raise ApiError(
            "Exportação Parquet indisponível: instale o extra 'export' (pyarrow).",
            {"install": 'pip install "robotica-api[export]"'},
        ) from None

    types = {
        "string": pa.string(),
        "int": pa.int64(),
        "bool": pa.bool_(),
        "float": pa.float64(),
        "timestamp": pa.timestamp("us", tz="UTC"),
    }
    arrow_schema = pa.schema([(name, types[kind]) for name, kind in schema.items()])
    table = pa.Table.from_pylist(normalize(rows, schema), schema=arrow_schema)
    sink = io.BytesIO()
    pq.write_table(table, sink, compression="snappy")
    return sink.getvalue()


def render(rows: list[dict], schema: Schema, fmt: str) -> tuple[bytes, str, str]:
    """Return ``(payload, mimetype, file extension)`` for the requested format."""
    if fmt not in FORMATS:
        raise ApiError("Formato de exportação inválido.", {"allowed": list(FORMATS)})
    mimetype, extension = FORMATS[fmt]
    payload = to_csv(rows, schema) if fmt == "csv" else to_parquet(rows, schema)
    return payload, mimetype, extension
