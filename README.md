# Robotics Competition API

[![CI](https://github.com/Kauan-V-Marques/robotica-api-flask/actions/workflows/ci.yml/badge.svg)](https://github.com/Kauan-V-Marques/robotica-api-flask/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.13-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3-000000?logo=flask&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-8.0-47A248?logo=mongodb&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-blue)

A REST API to run **robotics competitions**: robots registered by weight class, sumo matches,
line-follower timed runs and **standings computed inside MongoDB with aggregation pipelines**
(`$unwind`, `$group`, `$lookup`, `$setWindowFields`).

It grew out of my time as electronics captain of the OmegaBotz robotics team, where we always had to
keep track of the tournament table by hand. All sample data is fictional.

The web dashboard that consumes this API lives in
[ranking-robotica-web](https://github.com/Kauan-V-Marques/ranking-robotica-web).

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Ranking with MongoDB aggregation](#ranking-with-mongodb-aggregation)
- [API](#api)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Tests and quality](#tests-and-quality)
- [Project structure](#project-structure)

## Features

- **Robots** with a category and a weight validated against the category limit
- **Two competition formats**
  - **matches** (`partidas`: 3 kg, 500 g and 100 g sumo): 3 points per win, 1 per draw,
    tie-break by round difference, then wins
  - **time** (`tempo`: line follower): the best valid run counts; runs where the robot left the
    track are ignored
- **Standings** with shared positions on a full tie (1st, 1st, 3rd)
- **Career statistics** per robot across every event
- **Pydantic** validation and one JSON error format for every failure (400, 404, 409, 422, 503, 500)
- **OpenAPI 3** document served at `/api/openapi.yaml`, checked by the tests against the real routes
- `/health` endpoint used by the Docker healthcheck (503 when MongoDB is unreachable)
- `flask seed` command that loads a fictional sample competition

## Architecture

```mermaid
flowchart LR
    W["Web dashboard<br/>(ranking-robotica-web)"] -- "REST / JSON (CORS)" --> A
    C["curl · Postman · scripts"] -- REST --> A
    subgraph API ["Flask app (gunicorn)"]
        A["Blueprints<br/>robots · events · ranking"] --> V["Pydantic models<br/>validation + business rules"]
        A --> S["stats.py<br/>aggregation pipelines"]
        A --> E["errors.py<br/>uniform JSON errors"]
    end
    S -- aggregate --> M[("MongoDB 8<br/>robots · events · matches · runs")]
    A -- "CRUD" --> M
```

| Collection | What it stores | Indexes |
|---|---|---|
| `robots` | name, team, category, weight | unique `(team, name)`, `category` |
| `events` | name, city, start/end date | `start_date` |
| `matches` | event, category, round, both robots, rounds won, winner | `(event_id, category)`, `robot_a`, `robot_b` |
| `runs` | event, robot, time in ms, valid flag | `(event_id, category, time_ms)` |

## Ranking with MongoDB aggregation

The sumo table turns every match into two "sides" (one per robot) and lets the database do the math:

```python
[
    {"$match": {"event_id": event_id, "category": category}},
    {"$project": {"sides": [
        {"robot": "$robot_a", "for": "$score_a", "against": "$score_b"},
        {"robot": "$robot_b", "for": "$score_b", "against": "$score_a"},
    ]}},
    {"$unwind": "$sides"},
    {"$replaceRoot": {"newRoot": "$sides"}},
    {"$group": {
        "_id": "$robot",
        "wins":  {"$sum": {"$cond": [{"$gt": ["$for", "$against"]}, 1, 0]}},
        "draws": {"$sum": {"$cond": [{"$eq": ["$for", "$against"]}, 1, 0]}},
        ...
    }},
    {"$addFields": {"points": {"$add": [{"$multiply": ["$wins", 3]}, "$draws"]}}},
    {"$lookup": {"from": "robots", "localField": "_id", "foreignField": "_id", "as": "robot"}},
    {"$sort": {"points": -1, "round_diff": -1, "wins": -1}},
]
```

`$rank` accepts a single sort key, so the multi-criteria position (with shared places) is assigned in
Python by `assign_positions`. The line follower uses `$min` for the best run and `$setWindowFields`
with `$rank` for the position. Full code: [`robotica/stats.py`](robotica/stats.py).

## API

The complete contract is in [`robotica/openapi.yaml`](robotica/openapi.yaml) (also served at
`GET /api/openapi.yaml`; paste it into [Swagger Editor](https://editor.swagger.io) to browse it).

| Method | Route | Description |
|---|---|---|
| GET | `/api/robots/categories` | Categories, weight limit and format |
| GET / POST | `/api/robots?category=&team=` | List / register robots |
| GET / PATCH / DELETE | `/api/robots/{id}` | Read / rename or change weight / delete (only without history) |
| GET | `/api/robots/{id}/stats` | Wins, draws, losses, rounds and win rate |
| GET / POST | `/api/events` | List (most recent first) / create events |
| GET | `/api/events/{id}` | Event with a record count per category |
| GET / POST | `/api/events/{id}/matches?category=` | Sumo matches (listed in play order) |
| GET / POST | `/api/events/{id}/runs?robot_id=` | Line-follower timed runs |
| GET | `/api/events/{id}/ranking?category=` | Standings of a category |
| GET | `/api/openapi.yaml` | OpenAPI 3 document |
| GET | `/health` | API and database status |

### Examples

```bash
# Register a robot
curl -X POST localhost:8000/api/robots -H 'Content-Type: application/json' \
  -d '{"name": "Tornado", "team": "Equipe Alfa", "category": "sumo_3kg", "weight_g": 2980}'

# Record a match (best of 3) and a line-follower run
curl -X POST localhost:8000/api/events/$EVENT/matches -H 'Content-Type: application/json' \
  -d '{"robot_a": "'$ROBOT_A'", "robot_b": "'$ROBOT_B'", "score_a": 2, "score_b": 1, "round": "final"}'
curl -X POST localhost:8000/api/events/$EVENT/runs -H 'Content-Type: application/json' \
  -d '{"robot_id": "'$LINE_ROBOT'", "time_ms": 17620}'

# Standings
curl "localhost:8000/api/events/$EVENT/ranking?category=sumo_3kg"
```

`GET /api/events/{id}/ranking?category=seguidor_de_linha` on the sample data:

```json
{
  "event": { "id": "6b2a...", "name": "Copa Sorocaba de Robotica 2026" },
  "category": { "code": "seguidor_de_linha", "name": "Seguidor de linha", "max_weight_g": 1000, "mode": "tempo" },
  "ranking": [
    { "position": 1, "robot": "Raio",   "team": "Equipe Delta", "best_ms": 17620, "average_ms": 18398, "valid_runs": 3 },
    { "position": 2, "robot": "Cometa", "team": "Equipe Alfa",  "best_ms": 18110, "average_ms": 18271, "valid_runs": 2 },
    { "position": 3, "robot": "Coruja", "team": "Equipe Gama",  "best_ms": 21004, "average_ms": 21004, "valid_runs": 1 }
  ]
}
```

Every error has the same shape (messages are in Portuguese, the language of the competitions):

```json
{
  "error": "Dados inválidos.",
  "status": 400,
  "details": [{ "field": "", "message": "Value error, Peso acima do limite da categoria (500 g)." }]
}
```

| Status | When |
|---|---|
| 400 | Malformed JSON, unknown field, value out of range, unknown category |
| 404 | Unknown or malformed id |
| 409 | Same robot name twice in a team |
| 422 | Valid payload that breaks a rule (robots from different categories, match in a time category, deleting a robot with history...) |
| 503 | MongoDB unreachable |

## Getting started

**With Docker** (MongoDB + API, both with healthchecks):

```bash
docker compose up --build -d
docker compose exec api flask --app robotica seed   # fictional sample competition
curl localhost:8000/health
curl localhost:8000/api/events
```

**Locally** (needs a MongoDB on `localhost:27017`):

```bash
make install        # python -m venv .venv && pip install -e ".[dev]"
make seed           # flask --app robotica seed
make run            # flask --app robotica run --debug  ->  http://localhost:5000
```

Run `make` with no arguments to list every target (`lint`, `format`, `test`, `coverage`, `up`, ...).

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | `mongodb://localhost:27017/robotica` | Connection string (database name included) |
| `CORS_ORIGINS` | `*` | `*` or a comma-separated list of origins allowed on `/api/*` |
| `LOG_LEVEL` | `INFO` | Log level of the `robotica` loggers |
| `TEST_MONGO_URI` | `mongodb://localhost:27017` | Server used by the test suite |

See [`.env.example`](.env.example).

## Tests and quality

```bash
make test           # every test (needs MongoDB)
make test-unit      # unit tests only, no database
make coverage       # with a coverage report
make lint           # ruff check + ruff format --check, same as CI
```

87 **pytest** tests, ~99% line coverage:

- **Unit** (no database): Pydantic models (weight limit per category, event dates, score and time
  ranges), tie handling in the standings and the structure of the aggregation pipelines
- **Integration** against a real MongoDB (each run creates and drops its own database): weight
  rules, matches across categories, points table with tie-breaks, full ties, line-follower ranking
  ignoring invalid runs, career stats, runs listing, seed data, CORS, JSON error handlers (400, 404,
  405, 409, 422, 503, 500) and `/health`
- **Contract**: the OpenAPI document must list exactly the routes the app exposes

GitHub Actions runs ruff, the test suite on **Python 3.11, 3.12 and 3.13** against a MongoDB 8.0
service (failing under 90% coverage), validates `docker-compose.yml`, builds the Docker image with
layer caching and smoke-tests the container until its healthcheck reports `healthy`.

## Project structure

```text
robotica-api-flask/
├── robotica/
│   ├── __init__.py         # app factory, config from env vars, /health, /api/openapi.yaml
│   ├── db.py               # MongoDB client and indexes
│   ├── errors.py           # domain errors -> uniform JSON responses
│   ├── http.py             # request body parsing
│   ├── json_provider.py    # ObjectId/date serialization, _id -> id
│   ├── models.py           # categories and Pydantic input models
│   ├── stats.py            # aggregation pipelines and tie-aware positions
│   ├── seed.py             # `flask seed` sample competition (fictional)
│   ├── openapi.yaml        # OpenAPI 3 contract
│   └── routes/             # robots, events (matches + runs), ranking
├── tests/                  # unit, integration and contract tests
├── Dockerfile              # gunicorn, non-root user, HEALTHCHECK
├── docker-compose.yml      # MongoDB + API with healthchecks
├── Makefile                # dev shortcuts
└── .github/workflows/ci.yml
```

---

<details>
<summary>Português</summary>

### API de competições de robótica

API **Flask + MongoDB** para organizar competições de robótica: cadastro de robôs por categoria de
peso, partidas de sumô, tomadas de tempo do seguidor de linha e **ranking calculado pelo próprio
MongoDB** com pipelines de agregação.

- Sumô: vitória vale 3 pontos e empate 1, desempate por saldo de rounds e depois vitórias; empate
  total divide a posição
- Seguidor de linha: vale a melhor volta válida (voltas fora da pista não contam)
- Estatísticas de carreira, validação com Pydantic, erros em JSON padronizado, CORS configurável e
  documentação OpenAPI
- 87 testes com pytest (unidade, integração com MongoDB real e contrato OpenAPI), ruff, CI com
  Python 3.11 a 3.13 e build + smoke test da imagem Docker

Para rodar: `docker compose up --build -d` e `docker compose exec api flask --app robotica seed`.

</details>
