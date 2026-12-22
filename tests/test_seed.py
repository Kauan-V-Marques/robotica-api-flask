"""Opt-in auto-seed (SEED_ON_START): only into an empty database, exactly once, never duplicated."""

import os
import threading
import uuid

import pytest
from pymongo import MongoClient

from robotica import _flag, create_app
from robotica.seed import COLLECTIONS, MARKER_COLLECTION, MARKER_ID, ROBOTS, seed_if_empty

SERVER = os.environ.get("TEST_MONGO_URI", "mongodb://localhost:27017")

SAMPLE_COUNTS = {"robots": 10, "events": 1, "matches": 10, "runs": 8}


@pytest.fixture()
def fresh_db():
    """A brand-new database per test, so auto-seed really starts from an empty one."""
    name = f"robotica_seed_{uuid.uuid4().hex[:8]}"
    client = MongoClient(SERVER, tz_aware=True)
    yield client[name], f"{SERVER.rstrip('/')}/{name}"
    client.drop_database(name)
    client.close()


def counts(database):
    return {name: database[name].count_documents({}) for name in COLLECTIONS}


def start_app(uri, **config):
    app = create_app({"TESTING": True, "MONGO_URI": uri, **config})
    app.extensions["mongo_client"].close()
    return app


def test_empty_database_is_seeded_once_even_when_called_twice(fresh_db):
    database, _ = fresh_db

    first = seed_if_empty(database)
    second = seed_if_empty(database)

    assert first == {"event_id": first["event_id"], "robots": 10, "matches": 10, "runs": 8}
    assert second is None
    assert counts(database) == SAMPLE_COUNTS
    marker = database[MARKER_COLLECTION].find_one({"_id": MARKER_ID})
    assert marker["finished_at"] >= marker["started_at"]


def test_concurrent_calls_seed_exactly_once(fresh_db):
    """Simulates several gunicorn workers booting at the same moment, each with its own client."""
    database, uri = fresh_db
    workers = 8
    barrier = threading.Barrier(workers)
    results, errors = [], []

    def boot():
        client = MongoClient(uri, tz_aware=True)
        try:
            barrier.wait()
            results.append(seed_if_empty(client.get_default_database()))
        except Exception as error:  # pragma: no cover - surfaced by the assertion below
            errors.append(error)
        finally:
            client.close()

    threads = [threading.Thread(target=boot) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert sum(result is not None for result in results) == 1
    assert counts(database) == SAMPLE_COUNTS
    assert database.robots.count_documents({"name": ROBOTS[0][0]}) == 1


def test_flag_on_seeds_at_startup_and_a_restart_does_not_duplicate(fresh_db):
    database, uri = fresh_db

    start_app(uri, SEED_ON_START="true")
    start_app(uri, SEED_ON_START="true")

    assert counts(database) == SAMPLE_COUNTS


def test_database_with_data_is_left_untouched(fresh_db):
    database, uri = fresh_db
    database.robots.insert_one({"name": "Meu Robo", "team": "Minha Equipe", "category": "sumo_3kg"})

    assert seed_if_empty(database) is None
    start_app(uri, SEED_ON_START="true")

    assert counts(database) == {"robots": 1, "events": 0, "matches": 0, "runs": 0}
    assert database[MARKER_COLLECTION].count_documents({}) == 0


@pytest.mark.parametrize("value", [None, "false", "0", ""])
def test_flag_off_does_nothing(fresh_db, monkeypatch, value):
    database, uri = fresh_db
    if value is None:
        monkeypatch.delenv("SEED_ON_START", raising=False)
    else:
        monkeypatch.setenv("SEED_ON_START", value)

    start_app(uri)

    assert counts(database) == dict.fromkeys(COLLECTIONS, 0)


def test_flag_read_from_the_environment(fresh_db, monkeypatch):
    database, uri = fresh_db
    monkeypatch.setenv("SEED_ON_START", "TRUE")

    start_app(uri)

    assert counts(database) == SAMPLE_COUNTS


def test_failed_seed_releases_the_lock_so_the_next_start_retries(fresh_db, monkeypatch):
    database, _ = fresh_db

    def broken(_database):
        raise RuntimeError("connection dropped")

    monkeypatch.setattr("robotica.seed._insert_sample", broken)
    with pytest.raises(RuntimeError):
        seed_if_empty(database)
    assert database[MARKER_COLLECTION].count_documents({}) == 0

    monkeypatch.undo()
    assert seed_if_empty(database) is not None
    assert counts(database) == SAMPLE_COUNTS


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, True), (False, False), ("true", True), (" Yes ", True), ("1", True), ("on", True), ("no", False)],
)
def test_flag_parsing(value, expected):
    assert _flag(value) is expected
