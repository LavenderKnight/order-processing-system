# Operations

[Quick start](../README.md) · [Monitoring](observability.md) · [Testing](testing.md)

Run commands from the checkout with a generated `.env`. Use an isolated stack for failure and scaling exercises.

## Startup and service health

```sh
docker compose up -d --build --wait
docker compose ps -a
docker compose logs --tail=50 migrate api worker
```

PostgreSQL must become healthy before migrations and account provisioning run. The one-shot migrate container should exit with code 0. The API and worker start after it succeeds. [Liveness](http://localhost:8000/health/live) checks HTTP availability. [Readiness](http://localhost:8000/health/ready) also queries the orders table. Neither probe confirms that the scheduler is running.

## Worker controls

| Task | Command |
|---|---|
| Create or recreate the worker after configuration changes | `docker compose up -d worker` |
| Pause processing | `docker compose stop worker` |
| Start an existing stopped worker | `docker compose start worker` |
| Restart with unchanged configuration | `docker compose restart worker` |
| Follow sweeps across replicas | `docker compose logs -f --tail=20 worker` |
| Follow API requests | `docker compose logs -f --tail=20 api` |
| Run three workers | `docker compose up -d --scale worker=3 worker` |
| Return to one worker | `docker compose up -d --scale worker=1 worker` |

Press Ctrl+C to leave a log stream. Restarting a container retains its old environment. Use Compose up after changing .env.

### Verify recovery and scaling

1. Stop the worker, then [place two orders](api-guide.md) with different keys. Wait longer than the configured interval. Both remain PENDING unless an admin changes them.
2. Start the worker and follow the logs. A successful sweep reports a cutoff, count, correlation ID and duration. Check both histories after the next tick.
3. To observe concurrency, temporarily set BATCH_SIZE=2, stop processing, and create several pending orders. Start three workers with the scaling command above. Confirm one PROCESSING event per eligible order. A single fast worker can claim all batches.
4. Restore the previous batch size and return to one worker.

Each transaction locks a bounded batch using `FOR UPDATE SKIP LOCKED`. Other replicas skip locked rows. A failed transaction rolls back. Skipped or rolled-back rows can be picked up by a later sweep. Committed orders are no longer eligible.

## Inspect data

Open a PostgreSQL shell using the restricted application role. Use read-only queries during diagnosis.

```sh
docker compose exec db psql -U orders_app -d orders
```

```sql
SELECT status, count(*) FROM orders GROUP BY status ORDER BY status;

SELECT o.id, o.customer_id, o.status, sum(i.quantity * i.unit_price) AS total_inr
FROM orders AS o JOIN order_items AS i ON i.order_id = o.id
GROUP BY o.id ORDER BY o.created_at DESC, o.id DESC LIMIT 10;

SELECT order_id, previous_status, status, actor, actor_id, source, correlation_id, occurred_at
FROM order_history ORDER BY id DESC LIMIT 20;

SELECT operation, count(*) FROM idempotency
WHERE expires_at > now() GROUP BY operation ORDER BY count(*) DESC LIMIT 10;
```

Inside psql use `\dt` for tables, `\d orders` for constraints and indexes, and `\q` to exit. See the [data model](decisions/architecture.md).

## Upgrading an existing database

Revision `f213bc8e1790` assigns account UUIDs, backfills order ownership and replay keys and rebuilds the corresponding indexes. The v1 response field `customer_id` keeps the username at purchase time. Do not use this display label to identify the current owner. New API audit rows store the actor UUID internally. Historical and scheduler rows leave it null.

1. Schedule downtime for table locks and index builds. Stop all API and worker replicas with `docker compose stop api worker`. Back up the database and verify that you can restore it.
2. With the new checkout, run `docker compose build`, then `docker compose run --rm migrate`. Confirm `docker compose run --rm migrate alembic current` shows `f213bc8e1790`. Keep the original credentials and volume.
3. Start matching services with `docker compose up -d --wait`. Sign in again and restart pagination without old cursors. Existing successful replay records keep their original receipts.

**Rollback is lossy.** A downgrade to `eaf517ce39aa` removes account and audit UUIDs and restores ownership using current usernames. Re-upgrading generates different UUIDs. Restore a backup if identity continuity matters. Before running legacy code after renames, rotate JWT_SECRET and invalidate legacy replay records under maintenance. Reconcile pending retries first because clearing keys removes deduplication.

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

## Troubleshooting

| Symptom | First check |
|---|---|
| API does not start | Inspect db health and migrate exit status. Check port 8000 availability. |
| Orders remain pending | Check worker replicas, last sweep time, pending backlog, locks and the configured interval. |
| Login fails | Check the account password and token expiry. Editing seed passwords does not change existing accounts. |
| Unexpected 409 | Retrieve current status and compare the request body with the first use of that key. |
| Configuration seems stale | Recreate affected services with Compose up. Check for shell variables overriding .env. |
| Dashboard empty or traces absent | Follow [monitoring diagnostics](observability.md). |

Use `docker compose down` for the core stack. For a monitored stack use `docker compose --profile observability down`. Both retain the database volume. Removing the volume destroys persisted orders.
