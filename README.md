# Order Processing System

A Python 3.13 FastAPI service for placing, tracking and cancelling multi-item orders. A separate APScheduler worker advances pending orders every five minutes. PostgreSQL 17 stores the catalogue, price snapshots, history and retry results.

## Run a live demo

Requires Docker with Compose v2 or later, Python 3.10+ for the two helper scripts, and free localhost port 8000. Run from the repository root. No host PostgreSQL or Python packages are needed.

```sh
git clone https://github.com/LavenderKnight/order-processing-system.git
cd order-processing-system
python scripts/setup.py --demo
docker compose up -d --build --wait
python scripts/demo.py
```

Use `python3` where needed. Setup generates private random local credentials in an ignored `.env` and preserves existing files. **Omit --demo to use the default five-minute schedule.** Demo mode uses 15 seconds. To change an existing setup, edit ORDER_PROCESSING_INTERVAL_SECONDS and rerun Compose.

The demo logs in, cancels a pending order, submits a second order twice with the same key, checks its INR 2,298.98 total, waits for the actual worker, verifies a late cancellation fails, then ships and delivers it. The last two lines should be:

```text
PENDING -> PROCESSING -> SHIPPED -> DELIVERED
Demo passed
```

Open [Swagger UI](http://localhost:8000/docs) or [OpenAPI](http://localhost:8000/openapi.json). In **Authorize**, enter `alice`, `bob` or `admin` and the corresponding password from your local .env. Leave client credentials blank. Customers see only their own orders. Admins see and can cancel any pending order and alone can update fulfillment. Creation always uses the signed-in identity.

Check `docker compose ps -a` and `docker compose logs migrate api worker` if startup stalls. The one-shot migrate container should exit with code 0. Stop with `docker compose down`. The database volume persists. Changing passwords in .env alone does not reset existing seeded accounts or the PostgreSQL owner. Never commit the generated file.

## Upgrading an existing database

Revision `f213bc8e1790` assigns account UUIDs, backfills order ownership and replay keys and rebuilds the corresponding indexes. The v1 response field `customer_id` keeps the username at purchase time. Do not use this display label to identify the current owner. New API audit rows store the actor UUID internally. Historical and scheduler rows leave it null.

1. Schedule downtime for table locks and index builds. Stop all API and worker replicas with `docker compose stop api worker`. Back up the database and verify that you can restore it.
2. With the new checkout, run `docker compose build`, then `docker compose run --rm migrate`. Confirm `docker compose run --rm migrate alembic current` shows `f213bc8e1790`. Keep the original credentials and volume.
3. Start matching services with `docker compose up -d --wait`. Sign in again and restart pagination without old cursors. Existing successful replay records keep their original receipts.

**Rollback is lossy.** A downgrade to `eaf517ce39aa` removes account and audit UUIDs and restores ownership using current usernames. Re-upgrading generates different UUIDs. Restore a backup if identity continuity matters. Before running legacy code after renames, rotate JWT_SECRET and invalidate legacy replay records under maintenance. Reconcile pending retries first because clearing keys removes deduplication.

## HTTP contract

Paths below are relative to `/api/v1`. Pass the login result as `Authorization: Bearer <access_token>`. A fresh **Idempotency-Key** header is required for each distinct order mutation. Reuse the same key and body for retries. A UUID is a convenient choice.

| Method and path | Purpose | Success |
|---|---|---|
| POST /token | Form fields username and password | 200 |
| GET /products | Active catalogue and INR prices | 200 |
| POST /orders | Create a pending order | 201 + Location |
| GET /orders/{id} | Current order with price snapshots | 200 |
| GET /orders?status=PENDING&limit=20 | Newest first, optional filter and cursor | 200 |
| PATCH /orders/{id}/status | Admin fulfillment change | 200 |
| POST /orders/{id}/cancel | Cancel while pending, no body | 200 |
| GET /orders/{id}/history | Chronological audit trail | 200 |

Example creation body:

```json
{"items":[{"product_id":"PROD-001","quantity":2},{"product_id":"PROD-002","quantity":1}]}
```

Send 1–100 distinct active products, each with an integer quantity of 1–1000. Unknown fields, including caller-supplied prices, are rejected. Decimal amounts are returned as strings. For a manual status update use `{"status":"PROCESSING"}`, then SHIPPED, then DELIVERED. Only the cancel endpoint can set CANCELLED. Repeating the current state leaves timestamps and history unchanged.

- Missing or malformed keys and invalid cursors return 400. Authentication failures return 401, and customer fulfillment attempts return 403. Missing and inaccessible orders both return 404.
- Illegal transitions and key reuse with a different payload return 409. Invalid items or request schemas return 422. Database errors return 503. Use X-Correlation-ID to investigate.
- Keys accept 1–128 ASCII letters, digits or `._:-`. Scope is caller, operation and resource. Successful retries replay the original order body and status with `Idempotency-Replayed: true`, even after subsequent transitions. GET returns current state. Array order matters. Failed writes roll back the claim. A new key or an expired key may create another order.
- Pass next_cursor unchanged with the same filter and identity. Cursors are signed, expire after one hour and are not encrypted. Limit is 1–100. Pages are not a point-in-time snapshot.

## Architecture

```mermaid
flowchart LR
  Client --> API[FastAPI]
  API --> Service[Order service]
  Service --> Rules[Domain transition policy]
  Service --> DB[(PostgreSQL)]
  Worker[APScheduler worker] --> Rules
  Worker --> DB
  API --> Monitoring[Prometheus and Tempo]
  Worker --> Monitoring
  Monitoring --> Grafana
```

The [service](src/order_processing/service.py) owns transaction boundaries, [repository](src/order_processing/infrastructure/repository.py) owns common queries and the [domain](src/order_processing/domain/orders.py) has no web or database dependencies. The [worker](src/order_processing/worker.py) uses short set-based transactions. [Design decisions and failure modes](docs/decisions/architecture.md) explain concurrency, scheduling and trade-offs.

## Configuration

| Variable | Default or source | Meaning |
|---|---|---|
| POSTGRES_PASSWORD, RUNTIME_PASSWORD | generated | Database owner and restricted application login |
| JWT_SECRET | generated | 32+ characters for token and cursor signing, separate audiences |
| ALICE_PASSWORD, BOB_PASSWORD, ADMIN_PASSWORD | generated | Seeded once, minimum 12 characters |
| GRAFANA_PASSWORD | generated | Local dashboard admin |
| ORDER_PROCESSING_INTERVAL_SECONDS | 300 | UTC-aligned sweep frequency |
| BATCH_SIZE | 500 | Maximum rows per processing or cleanup transaction |
| REPLAY_HOURS | 24 | Successful mutation replay period |
| DATABASE_URL | supplied by Compose | SQLAlchemy postgresql+psycopg URL |
| TEST_DATABASE_URL | unset | Dedicated disposable integration database |
| METRICS_PORT | Compose sets 9100 | Internal /metrics listener for each process |
| OTEL_EXPORTER_OTLP_ENDPOINT | empty | Enable HTTP trace export when set |
| API_HOST | 127.0.0.1 locally | Container listens on all interfaces with host binding limited to loopback |

## Observability

Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo:4318` in .env, then run:

```sh
docker compose --profile observability up -d --build --wait
python scripts/demo.py
```

Open [Grafana](http://localhost:3000/d/orders) as admin using GRAFANA_PASSWORD. The dashboard covers traffic, errors, latency, transitions, retries, backlog and worker activity. Use Explore → Tempo to find an API or worker trace ID from JSON logs. Metrics and trace storage are internal and ephemeral. Clear the exporter setting when disabling this profile. Health probes are [live](http://localhost:8000/health/live) and [ready](http://localhost:8000/health/ready).

## Development and verification

Use uv with Python 3.13. From the checkout:

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests scripts
uv run pytest -q
```

Without TEST_DATABASE_URL the PostgreSQL tests skip. For the full suite use an **isolated disposable PostgreSQL 17 database**. Tests insert accounts and orders, and execute global sweeps. Never target the demo or a shared environment. Example in PowerShell with a dedicated test container:

```powershell
docker run -d --name orders-test -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
# Wait until pg_isready reports accepting connections
docker exec orders-test pg_isready -U postgres
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres:test@localhost:55432/postgres'
$env:DATABASE_URL = $env:TEST_DATABASE_URL
uv run alembic upgrade head
uv run alembic check
uv run pytest -q
docker stop orders-test
docker rm orders-test
```

Use a separate terminal for the demo. The [CI workflow](.github/workflows/ci.yml) additionally exercises rollback and the Compose demo. Local Python execution uses PYTHONPATH=src with the database URL and credentials exported, then `uv run python -m order_processing.auth` to seed and separate `uv run python -m order_processing` and `uv run python -m order_processing.worker` processes. The launcher selects a Psycopg-compatible event loop on Windows.

## Boundaries

The Compose configuration targets local development. The service excludes inventory reservations, payments, shipping integrations, registration and refunds. The demo uses local credentials and 30-minute bearer tokens. External deployment would require managed identity and secret rotation, TLS, rate and body limits, durable monitoring, backups and measured capacity targets. Compose publishes one API port. Scaling API replicas requires an ingress or load balancer. Workers can share the database. No throughput target is claimed.
