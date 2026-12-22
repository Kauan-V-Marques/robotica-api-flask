# Robotics Competition API

[![CI](https://github.com/Kauan-V-Marques/robotica-api-flask/actions/workflows/ci.yml/badge.svg)](https://github.com/Kauan-V-Marques/robotica-api-flask/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.13-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3-000000?logo=flask&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-8.0-47A248?logo=mongodb&logoColor=white)
![Parquet](https://img.shields.io/badge/export-CSV%20%7C%20Parquet-50ABF1?logo=apache&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-blue)

A REST API to run **robotics competitions**: robots registered by weight class, sumo matches,
line-follower timed runs and **standings computed inside MongoDB with aggregation pipelines**
(`$unwind`, `$group`, `$lookup`, `$facet`, `$setWindowFields`, `$median`, `$percentile`), plus an
analytics layer on top: event statistics, team leaderboard, **Elo ratings**, head-to-head records
and **CSV / Parquet exports** ready for pandas, DuckDB or Power BI.

It grew out of my time as electronics captain of the OmegaBotz robotics team, where we always had to
keep track of the tournament table by hand. All sample data is fictional.

The web dashboard that consumes this API lives in
[ranking-robotica-web](https://github.com/Kauan-V-Marques/ranking-robotica-web).

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Ranking with MongoDB aggregation](#ranking-with-mongodb-aggregation)
- [Analytics and exports](#analytics-and-exports)
- [API](#api)
- [Observability](#observability)
- [Getting started](#getting-started)
- [Deploy for free (Render + MongoDB Atlas)](#deploy-for-free-render--mongodb-atlas)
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
- **Event statistics**: draw and shutout rates, rounds per match, per-round breakdown and the
  lap-time distribution (best, mean, median, p90, standard deviation) of the line follower
- **Team leaderboard** (all robots of a team add up), **Elo ratings** across events with a
  per-robot rating history, and **head-to-head** records between two robots
- **CSV and Apache Parquet exports** of matches, runs and rankings with typed columns
- **Pagination and filters** on every list (`limit`/`offset`, `X-Total-Count` and `Link` headers,
  text search, date range, round, validity)
- **Observability**: `X-Request-ID` correlation ids (also in error bodies and logs), one access log
  line per request and a Prometheus `/metrics` endpoint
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

## Analytics and exports

**Event statistics** (`GET /api/events/{id}/stats`) come from two aggregations: one `$facet` over
the matches (summary + per-round breakdown in a single pass) and one `$group` over the runs that
pushes the valid lap times into an array and summarises it with `$median`, `$percentile` and
`$stdDevPop` (MongoDB 7+). On the sample data:

```json
"seguidor_de_linha": {
  "mode": "tempo", "runs": 8, "valid_runs": 6, "valid_rate": 0.75, "robots": 3,
  "best_ms": 17620, "worst_ms": 21004, "mean_ms": 18790, "median_ms": 18110, "p90_ms": 21004, "stddev_ms": 1238.6
}
```

**Elo ratings** (`GET /api/ratings?category=sumo_3kg`): a points table only compares robots inside
one event, so the API also replays every match of a category in chronological order with the
classic Elo update (start 1500, K = 32). Beating a strong robot is worth more than beating a weak
one, and strength carries across events. The engine is pure Python
([`robotica/ratings.py`](robotica/ratings.py)) and unit-tested without a database;
`GET /api/robots/{id}/rating-history` returns the before/after rating of every match, ready for a
line chart.

**Exports** (`GET /api/events/{id}/export/{matches|runs|ranking}?format=csv|parquet`): flat,
denormalised rows (robot names and teams resolved with `$lookup`) for spreadsheets and BI tools.
Each dataset declares its column types once, so the Parquet file keeps `int64`, `bool` and UTC
`timestamp` columns instead of strings. CSV files carry a UTF-8 BOM so Excel shows accents properly.

```bash
curl -OJ "localhost:8000/api/events/$EVENT/export/matches"                  # matches_<id>_<date>.csv
curl -o runs.parquet "localhost:8000/api/events/$EVENT/export/runs?format=parquet"
python -c "import pandas as pd; print(pd.read_parquet('runs.parquet').query('valid').groupby('robot').time_ms.describe())"
```

## API

The complete contract is in [`robotica/openapi.yaml`](robotica/openapi.yaml) (also served at
`GET /api/openapi.yaml`; paste it into [Swagger Editor](https://editor.swagger.io) to browse it).

| Method | Route | Description |
|---|---|---|
| GET | `/api/robots/categories` | Categories, weight limit and format |
| GET / POST | `/api/robots?category=&team=&q=` | List (paginated, searchable) / register robots |
| GET / PATCH / DELETE | `/api/robots/{id}` | Read / rename or change weight / delete (only without history) |
| GET | `/api/robots/{id}/stats` | Wins, draws, losses, rounds and win rate |
| GET / POST | `/api/events?city=&from=&to=` | List (most recent first) / create events |
| GET | `/api/events/{id}` | Event with a record count per category |
| GET / POST | `/api/events/{id}/matches?category=&round=&robot_id=` | Sumo matches (listed in play order) |
| GET / POST | `/api/events/{id}/runs?robot_id=&valid=` | Line-follower timed runs |
| GET | `/api/events/{id}/ranking?category=` | Standings of a category |
| GET | `/api/events/{id}/stats` | Per-category statistics of an event |
| GET | `/api/events/{id}/export/{dataset}?format=&category=` | CSV / Parquet download of `matches`, `runs` or `ranking` |
| GET | `/api/teams/leaderboard?event_id=&category=` | Points table aggregated by team |
| GET | `/api/ratings?category=&event_id=` | Elo ratings of a match category |
| GET | `/api/robots/{id}/rating-history` | Elo rating before/after each match |
| GET | `/api/robots/{id}/head-to-head/{other}` | Record and matches between two robots |
| GET | `/api/openapi.yaml` | OpenAPI 3 document |
| GET | `/metrics` | Prometheus metrics |
| GET | `/health` | API and database status |

### Pagination

Lists stay plain JSON arrays (the dashboard keeps working) and accept `limit` (1-500) and
`offset`. Paging metadata travels in headers, like the GitHub API:

```http
GET /api/robots?limit=2&offset=2
X-Total-Count: 10
Link: <http://localhost:8000/api/robots?limit=2&offset=4>; rel="next", <http://localhost:8000/api/robots?limit=2&offset=0>; rel="prev"
```

In the aggregations, `$skip`/`$limit` run right after `$sort`, so the `$lookup` stages only touch
the returned page.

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
  "details": [{ "field": "", "message": "Value error, Peso acima do limite da categoria (500 g)." }],
  "request_id": "9f8a8634d4d44eb8a249e1ab7cd4f8ea"
}
```

| Status | When |
|---|---|
| 400 | Malformed JSON, unknown field, value out of range, unknown category, bad paging/filter parameter |
| 404 | Unknown or malformed id |
| 409 | Same robot name twice in a team |
| 422 | Valid request that breaks a rule (robots from different categories, match in a time category, Elo for a time category, deleting a robot with history...) |
| 503 | MongoDB unreachable |

## Observability

- **Correlation ids**: every response has an `X-Request-ID` header. A caller-provided id (8-128
  safe characters) is kept, so one request can be followed from the dashboard through a proxy to
  this API; otherwise a UUID is generated. The id is also returned in error bodies and logged.
- **Access log**: one `key=value` line per request on the `robotica.access` logger, e.g.
  `method=GET path=/api/ratings status=200 duration_ms=4.2 request_id=...`
- **Prometheus** (`GET /metrics`, no extra dependency): `http_requests_total` and the
  `http_request_duration_seconds` histogram labelled by **route template** (`/api/robots/<robot_id>`,
  never the raw path, to keep cardinality bounded), `robotica_database_up` and
  `robotica_documents{collection=...}`. Counters are per worker process.

```text
http_requests_total{method="GET",endpoint="/api/events/<event_id>/ranking",status="200"} 42
http_request_duration_seconds_bucket{method="GET",endpoint="/api/events/<event_id>/ranking",le="0.025"} 40
robotica_documents{collection="matches"} 10
```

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
make install        # python -m venv .venv && pip install -e ".[dev]" (includes pyarrow)
make seed           # flask --app robotica seed
make run            # flask --app robotica run --debug  ->  http://localhost:5000
```

Parquet export needs the optional `export` extra (`pip install -e ".[export]"`); the Docker image
already includes it. Run `make` with no arguments to list every target (`lint`, `format`, `test`, `coverage`, `up`, ...).

## Deploy for free (Render + MongoDB Atlas)

The repository ships a [`render.yaml`](render.yaml) Blueprint, so a live copy of the API costs nothing
and takes about ten minutes on the free tiers of both services.

**1. MongoDB Atlas (free M0 cluster)**

1. Sign up at [mongodb.com/cloud/atlas](https://www.mongodb.com/cloud/atlas/register) and click
   **Create** → choose **M0 (Free)**, provider **AWS** and region **Oregon (us-west-2)**, next to the
   Render region set in `render.yaml` → **Create Deployment**.
2. **Security → Database Access** → **Add New Database User** → *Password* authentication, pick a username,
   click **Autogenerate Secure Password** and copy it → role **Read and write to any database** →
   **Add User**.
3. **Security → Network Access** → **Add IP Address** → **Allow Access from Anywhere** (`0.0.0.0/0`) →
   **Confirm**. Render's free plan has no static outbound IP, so there is no narrower range to add;
   the database user and its strong password are what protect the cluster.
4. **Clusters** → **Connect** → **Drivers** → copy the `mongodb+srv://...` string, put the password
   in place of `<db_password>` and add the database name **`/robotica`** right after `.mongodb.net`:

   ```text
   mongodb+srv://robotica:<password>@cluster0.abcde.mongodb.net/robotica?retryWrites=true&w=majority&appName=Cluster0
   ```

   `mongodb+srv://` URIs work out of the box: PyMongo 4 depends on `dnspython`, which resolves the
   SRV record. Without `/robotica` the API falls back to a database named `robotica` anyway.

**2. Render (free web service)**

1. Sign up at [render.com](https://render.com) with GitHub and fork or connect this repository.
2. **New** → **Blueprint** → select the repository → Render reads `render.yaml` (Docker web service,
   plan *free*, region Oregon, health check on `/health`).
3. Paste the Atlas URI into **`MONGO_URI`** when asked → **Apply**. The other variables come from
   the Blueprint: `SEED_ON_START=true`, `CORS_ORIGINS=https://kauan-v-marques.github.io`,
   `LOG_LEVEL=INFO`.
4. Wait for the first deploy to turn **Live**, then open `https://<service>.onrender.com/health`
   (it should say `"database": "ok"`) and `https://<service>.onrender.com/api/events`.

There is no shell on the free plan, so **`SEED_ON_START=true`** loads the fictional sample
competition on startup, **only while the database is empty**: a marker document with a unique `_id`
makes exactly one of the two gunicorn workers seed, and once there is data (sample or real) restarts
and redeploys leave it untouched. Set it to `false` if you do not want the sample data.

**3. Open the ranking with the live API**

```text
https://kauan-v-marques.github.io/ranking-robotica-web/?api=https://<service>.onrender.com
```

**Cold start:** free Render services sleep after 15 minutes without traffic and take about
50 seconds to wake up on the next request. The dashboard shows a *waking up the server* message and
keeps retrying for up to 90 seconds before giving up; after that, everything answers at normal
speed. If you fork the dashboard to another domain, add that origin to `CORS_ORIGINS`
(comma-separated).

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | `mongodb://localhost:27017/robotica` | Connection string (database name included) |
| `CORS_ORIGINS` | `*` | `*` or a comma-separated list of origins allowed on `/api/*` |
| `LOG_LEVEL` | `INFO` | Log level of the `robotica` loggers |
| `SEED_ON_START` | `false` | `true` loads the sample competition at startup, only into an empty database |
| `PORT` | `8000` | Port gunicorn binds to inside the container (Render sets its own) |
| `TEST_MONGO_URI` | `mongodb://localhost:27017` | Server used by the test suite |

See [`.env.example`](.env.example).

## Tests and quality

```bash
make test           # every test (needs MongoDB)
make test-unit      # unit tests only, no database
make coverage       # with a coverage report
make lint           # ruff check + ruff format --check, same as CI
```

159 **pytest** tests, ~99% line coverage:

- **Unit** (no database): Pydantic models (weight limit per category, event dates, score and time
  ranges), tie handling in the standings, the structure of the aggregation pipelines, the Elo engine
  (expected score, zero-sum updates, upsets, history), CSV/Parquet serialization with typed columns
  and the Prometheus histogram
- **Integration** against a real MongoDB (each run creates and drops its own database): weight
  rules, matches across categories, points table with tie-breaks, full ties, line-follower ranking
  ignoring invalid runs, career stats, event statistics (median/p90/std dev), team leaderboard,
  ratings and rating history, head-to-head, exports, pagination headers and every filter, request
  ids, `/metrics`, seed data, opt-in auto-seed (empty database only, exactly once under concurrent
  workers), CORS, JSON error handlers (400, 404, 405, 409, 422, 503, 500) and
  `/health`
- **Contract**: the OpenAPI document must list exactly the routes the app exposes

GitHub Actions runs ruff, the test suite on **Python 3.11, 3.12 and 3.13** against a MongoDB 8.0
service (failing under 90% coverage), validates `docker-compose.yml`, builds the Docker image with
layer caching and smoke-tests the container until its healthcheck reports `healthy`, then seeds it
and checks the statistics, ratings, CSV and Parquet exports and `/metrics` end to end. A second
container runs the Render setup (`PORT=10000`, `SEED_ON_START=true`) and must come up healthy with
exactly one sample event, also after a restart.

## Project structure

```text
robotica-api-flask/
├── robotica/
│   ├── __init__.py         # app factory, config from env vars, /health, /api/openapi.yaml
│   ├── observability.py    # X-Request-ID, access log, Prometheus /metrics
│   ├── pagination.py       # limit/offset, X-Total-Count and Link headers, query-arg parsing
│   ├── ratings.py          # Elo engine (pure Python)
│   ├── export.py           # typed CSV / Parquet serialization
│   ├── db.py               # MongoDB client and indexes
│   ├── errors.py           # domain errors -> uniform JSON responses
│   ├── http.py             # request body parsing
│   ├── json_provider.py    # ObjectId/date serialization, _id -> id
│   ├── models.py           # categories and Pydantic input models
│   ├── stats.py            # aggregation pipelines and tie-aware positions
│   ├── seed.py             # `flask seed` sample competition (fictional) + SEED_ON_START
│   ├── openapi.yaml        # OpenAPI 3 contract
│   └── routes/             # robots, events (matches + runs), ranking, analytics
├── tests/                  # unit, integration and contract tests
├── Dockerfile              # gunicorn on $PORT (8000 by default), non-root user, HEALTHCHECK
├── render.yaml             # Render Blueprint (free plan) for the live demo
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
- Camada analítica: estatísticas por evento (mediana, p90, desvio padrão), ranking por equipe,
  rating Elo com histórico, confronto direto e exportação CSV / Parquet
- Paginação e filtros nas listagens, `X-Request-ID` para rastrear requisições e métricas Prometheus
  em `/metrics`
- 159 testes com pytest (unidade, integração com MongoDB real e contrato OpenAPI), ruff, CI com
  Python 3.11 a 3.13 e build + smoke test da imagem Docker

Para rodar: `docker compose up --build -d` e `docker compose exec api flask --app robotica seed`.

Deploy gratuito: cluster M0 no MongoDB Atlas (usuário do banco + acesso `0.0.0.0/0`, URI
`mongodb+srv://.../robotica`) e, no Render, **New → Blueprint** com este repositório colando a URI em
`MONGO_URI`. Com `SEED_ON_START=true` a competição de exemplo é carregada só se o banco estiver vazio.
Passo a passo em [Deploy for free](#deploy-for-free-render--mongodb-atlas).

</details>
