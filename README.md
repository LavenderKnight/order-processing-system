# Order Processing System

[![Verify](https://github.com/LavenderKnight/order-processing-system/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/LavenderKnight/order-processing-system/actions/workflows/ci.yml)

A Python 3.13 and FastAPI backend for multi-item orders. PostgreSQL 17 stores purchase prices, order history and retry receipts. An independently scalable APScheduler worker moves pending orders into processing every five minutes.

## Quick start

Install Git, Docker with Compose v2 or later and Python 3.10+ for the two helper scripts. Use Linux containers and leave localhost port 8000 free. Use `python3` if required. Compose supplies PostgreSQL and all application dependencies.

```sh
git clone https://github.com/LavenderKnight/order-processing-system.git
cd order-processing-system
python scripts/setup.py --demo
docker compose up -d --build --wait
python scripts/demo.py
```

The startup command runs migrations, seeds the catalogue and accounts, and starts **both the API and worker**. The demo cancels one order, retries another creation, checks the INR 2,298.98 receipt, waits for automatic processing, verifies that late cancellation fails, then ships and delivers the order. It creates real records in the local database.

```text
PENDING -> PROCESSING -> SHIPPED -> DELIVERED
Demo passed
```

**Choose the schedule at setup.** For the default 300-second interval, use `python scripts/setup.py` in place of the demo setup command. Demo mode uses 15 seconds. Setup preserves an existing `.env`. To change the interval later, edit `ORDER_PROCESSING_INTERVAL_SECONDS` and run `docker compose up -d --wait`. Keep the generated credentials private.

## Service directory

| Service | Access |
|---|---|
| Interactive API | [Swagger UI](http://localhost:8000/docs) · [ReDoc](http://localhost:8000/redoc) · [OpenAPI JSON](http://localhost:8000/openapi.json) |
| Health | [Liveness](http://localhost:8000/health/live) · [Database readiness](http://localhost:8000/health/ready) |
| Scheduled processing | `docker compose logs -f worker` |
| Grafana, optional | [Sign in](http://localhost:3000) · [Order processing dashboard](http://localhost:3000/d/orders) |
| Internal services | PostgreSQL at `db:5432`, Prometheus at `prometheus:9090`, Tempo at `tempo:3200` |

In Swagger, select **Authorize**. Use `alice` or `bob` for customer access and `admin` for fulfillment. Read the matching password from `.env`. For Grafana use `admin` and the separate `GRAFANA_PASSWORD`.

To start monitoring, set `OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo:4318` in `.env`, then run:

```sh
docker compose --profile observability up -d --build --wait
python scripts/demo.py
```

Stop all services with `docker compose --profile observability down`. PostgreSQL data persists in the named volume.

## Guides

| Task | Guide |
|---|---|
| Place, cancel, ship and track an order | [API workflows, permissions and retries](docs/api-guide.md) |
| Manage worker replicas, inspect PostgreSQL or upgrade an installation | [Operations and troubleshooting](docs/operations.md) |
| Interpret metrics, audit events and traces | [Observability](docs/observability.md) |
| Run unit, integration and concurrency tests | [Testing and verification](docs/testing.md) |
| Understand transaction boundaries, indexing and scaling | [Architecture decisions and data model](docs/decisions/architecture.md) |

## Order lifecycle

```mermaid
stateDiagram-v2
    [*] --> PENDING : Create
    PENDING --> PROCESSING : Scheduled sweep or admin
    PENDING --> CANCELLED : Owner or admin
    PROCESSING --> SHIPPED : Admin
    SHIPPED --> DELIVERED : Admin
    DELIVERED --> [*]
    CANCELLED --> [*]
```

A sweep processes eligible orders at the next UTC-aligned tick. An order placed just before a tick may leave PENDING immediately. The interval does not guarantee a cancellation window.

## Architecture

```mermaid
flowchart LR
    Client --> API[FastAPI]
    API --> Service[Order service]
    Service --> Rules[Transition policy]
    Worker[APScheduler worker] --> Rules
    Service --> DB[(PostgreSQL)]
    Worker --> DB
    Prometheus -->|scrape| API
    Prometheus -->|scrape| Worker
    API -->|traces| Tempo
    Worker -->|traces| Tempo
    Grafana --> Prometheus
    Grafana --> Tempo
```

The [service](src/order_processing/service.py) commits each order change, history event and replay result in one transaction. The [repository](src/order_processing/infrastructure/repository.py) retrieves orders by account UUID and snapshots catalogue prices. The [worker](src/order_processing/worker.py) shares the [domain rules](src/order_processing/domain/orders.py) and processes bounded batches with row locks.

## Boundaries

The Compose configuration targets local development. The service excludes inventory reservations, payments, shipping integrations, registration and refunds. The demo uses local credentials and 30-minute bearer tokens. External deployment would require managed identity and secret rotation, TLS, rate and body limits, durable monitoring, backups and measured capacity targets. Compose publishes one API port. Scaling API replicas requires an ingress or load balancer. Workers can share the database. No throughput target is claimed.
