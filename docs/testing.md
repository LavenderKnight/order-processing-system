# Testing and verification

[Quick start](../README.md) · [CI workflow](../.github/workflows/ci.yml) · [Run history](https://github.com/LavenderKnight/order-processing-system/actions/workflows/ci.yml)

## Local checks

Install uv and Python 3.13. Run from the repository root. The lockfile includes the development tools.

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests scripts
uv run pytest tests/unit -q
```

The [domain matrix](../tests/unit/test_orders.py) checks 25 fulfillment combinations and cancellation from all five states. No database is required for these tests.

## Full suite with PostgreSQL

Use a separate PowerShell session and a disposable database. The integration suite inserts accounts and orders, modifies catalogue data and runs global sweeps. **Never target a shared or running application database.** The following example uses a new container with a unique name and a loopback-only port. Ensure port 55432 is free.

```powershell
$testContainer = "orders-test-" + [guid]::NewGuid().ToString("N")
docker run -d --rm --name $testContainer -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
docker exec $testContainer pg_isready -U postgres -h 127.0.0.1
```

Repeat the readiness command until it reports **accepting connections**. Stop if container creation failed. Use the same terminal for the following checks.

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres:test@127.0.0.1:55432/postgres'
$env:DATABASE_URL = $env:TEST_DATABASE_URL
uv run alembic upgrade head
uv run alembic check
uv run pytest -q -ra
```

Expect 41 passing tests and no skips on this revision. Missing TEST_DATABASE_URL causes integration tests to skip. Alembic uses DATABASE_URL. Confirm the two variables target the same disposable database.

### Focused checks

| Behaviour | Command |
|---|---|
| Price precision and constraints | `uv run pytest tests/integration/test_catalogue.py -q` |
| Concurrent creation and replay expiry | `uv run pytest tests/integration/test_api.py -k "creation or retention" -q` |
| Concurrent workers, cancellation and recovery | `uv run pytest tests/integration/test_api.py -k "scheduler or locked_row" -q` |
| Renames, reused usernames and legacy tokens | `uv run pytest tests/integration/test_api.py -k "rename or legacy" -q` |
| Filtering, pagination and lifecycle | `uv run pytest tests/integration/test_api.py -k "pagination or lifecycle" -q` |

[API tests](../tests/integration/test_api.py) exercise the ASGI app and real PostgreSQL. The creation test submits six concurrent requests and expects five replays. The worker race accepts either valid winner and checks that each order has one resulting transition. A separate test holds a row lock, observes a skipped order and checks recovery after release.

### Cleanup

```powershell
docker stop $testContainer
Remove-Item Env:TEST_DATABASE_URL
Remove-Item Env:DATABASE_URL
```

The test container uses --rm and is removed on stop. Close the test terminal.

## End-to-end verification

Follow the [quick start](../README.md) in a separate terminal. The [demo](../scripts/demo.py) uses real HTTP and waits for the scheduled worker. Use [manual workflows](api-guide.md) for authorization checks. CI also runs migrations up, down to base and up again on a fresh service database before exercising the container deployment.

## Running Python processes directly

For local development with an independent migrated database, export DATABASE_URL, JWT_SECRET and the three account passwords described in [configuration](operations.md). Export PYTHONPATH=src and use the same environment in each terminal. Host processes do not automatically read the Compose .env file. Leave METRICS_PORT unset or assign different ports. Seed once with `uv run python -m order_processing.auth`. Start `uv run python -m order_processing` and `uv run python -m order_processing.worker` in separate terminals. The launcher selects a Psycopg-compatible event loop on Windows.
