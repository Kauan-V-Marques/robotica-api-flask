"""Load a sample competition (fictional data): ``flask --app robotica seed``.

``SEED_ON_START=true`` also loads it when the application starts, but only into an empty
database (see :func:`seed_if_empty`), for hosts without a shell such as Render's free plan.
"""

import logging
import random
from datetime import UTC, date, datetime, time, timedelta

import click
from flask import Flask
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from robotica.db import get_db

log = logging.getLogger("robotica.seed")

COLLECTIONS = ("robots", "events", "matches", "runs")
# A document with a fixed _id works as a lock: _id is always unique, so when several
# gunicorn workers start at the same time exactly one insert succeeds.
MARKER_COLLECTION = "app_meta"
MARKER_ID = "sample_seed"

ROBOTS = [
    ("Tornado", "Equipe Alfa", "sumo_3kg", 2980),
    ("Rolo Compressor", "Equipe Beta", "sumo_3kg", 2995),
    ("Bigorna", "Equipe Gama", "sumo_3kg", 2970),
    ("Muralha", "Equipe Delta", "sumo_3kg", 2990),
    ("Faisca", "Equipe Alfa", "sumo_500g", 498),
    ("Pimenta", "Equipe Beta", "sumo_500g", 495),
    ("Formiga", "Equipe Gama", "sumo_500g", 499),
    ("Cometa", "Equipe Alfa", "seguidor_de_linha", 410),
    ("Raio", "Equipe Delta", "seguidor_de_linha", 385),
    ("Coruja", "Equipe Gama", "seguidor_de_linha", 450),
]

# (robot A, robot B, rounds A, rounds B, round)
MATCHES = [
    ("Tornado", "Rolo Compressor", 2, 1, "classificatoria"),
    ("Bigorna", "Muralha", 0, 2, "classificatoria"),
    ("Tornado", "Bigorna", 2, 0, "classificatoria"),
    ("Rolo Compressor", "Muralha", 1, 1, "classificatoria"),
    ("Tornado", "Muralha", 1, 2, "classificatoria"),
    ("Rolo Compressor", "Bigorna", 2, 0, "classificatoria"),
    ("Muralha", "Tornado", 2, 1, "final"),
    ("Faisca", "Pimenta", 2, 0, "classificatoria"),
    ("Pimenta", "Formiga", 2, 1, "classificatoria"),
    ("Formiga", "Faisca", 0, 2, "classificatoria"),
]

RUNS = {"Cometa": [18432, 17950, 18110], "Raio": [17620, 19870, 17705], "Coruja": [21004, 20456]}


def _midnight(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


def load_sample_data() -> dict:
    """Wipe the collections and insert one fictional event. Deterministic (fixed RNG seed)."""
    database = get_db()
    for name in COLLECTIONS:
        database[name].delete_many({})
    return _insert_sample(database)


def is_empty(database: Database) -> bool:
    """True when none of the competition collections has a document."""
    return all(database[name].find_one({}, {"_id": 1}) is None for name in COLLECTIONS)


def seed_if_empty(database: Database) -> dict | None:
    """Insert the sample competition only into an empty database; never deletes anything.

    Safe to call from several processes at once: the first one to create the marker document
    seeds, the others see the duplicate key and skip. Returns the summary, or ``None`` when
    nothing was done.
    """
    if not is_empty(database):
        log.info("auto-seed skipped: the database already has data")
        return None
    try:
        database[MARKER_COLLECTION].insert_one({"_id": MARKER_ID, "started_at": datetime.now(UTC)})
    except DuplicateKeyError:
        log.info("auto-seed skipped: another process already seeded (or is seeding)")
        return None
    try:
        result = _insert_sample(database)
    except Exception:
        # Release the lock so the next start can try again
        database[MARKER_COLLECTION].delete_one({"_id": MARKER_ID})
        raise
    database[MARKER_COLLECTION].update_one({"_id": MARKER_ID}, {"$set": {"finished_at": datetime.now(UTC)}})
    log.info("auto-seed loaded the sample competition: %s", result)
    return result


def _insert_sample(database: Database) -> dict:
    start = _midnight(date(2026, 11, 14))
    event_id = database.events.insert_one(
        {
            "name": "Copa Sorocaba de Robotica 2026",
            "city": "Sorocaba, SP",
            "start_date": start,
            "end_date": _midnight(date(2026, 11, 15)),
        }
    ).inserted_id
    # Matches and runs happen during the event, 10 minutes apart starting at 09:00 UTC
    schedule = (start + timedelta(hours=9, minutes=10 * i) for i in range(1000))

    now = datetime.now(UTC)
    ids = {}
    for name, team, category, weight in ROBOTS:
        ids[name] = database.robots.insert_one(
            {"name": name, "team": team, "category": category, "weight_g": weight, "created_at": now}
        ).inserted_id

    categories = {name: category for name, _, category, _ in ROBOTS}
    for a, b, score_a, score_b, round_name in MATCHES:
        winner = None if score_a == score_b else (ids[a] if score_a > score_b else ids[b])
        database.matches.insert_one(
            {
                "event_id": event_id,
                "category": categories[a],
                "round": round_name,
                "robot_a": ids[a],
                "robot_b": ids[b],
                "score_a": score_a,
                "score_b": score_b,
                "winner": winner,
                "played_at": next(schedule),
            }
        )

    rng = random.Random(42)
    for name, times in RUNS.items():
        for time_ms in times:
            database.runs.insert_one(
                {
                    "event_id": event_id,
                    "category": "seguidor_de_linha",
                    "robot_id": ids[name],
                    "time_ms": time_ms,
                    "valid": rng.random() > 0.1,
                    "run_at": next(schedule),
                }
            )

    runs = sum(len(times) for times in RUNS.values())
    return {"event_id": str(event_id), "robots": len(ROBOTS), "matches": len(MATCHES), "runs": runs}


def register_seed_command(app: Flask) -> None:
    @app.cli.command("seed")
    def seed():
        """Wipe the data and load the sample competition."""
        result = load_sample_data()
        click.echo(f"Competicao de exemplo criada: {result}")
