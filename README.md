# Order processing system

Implemented so far: order lifecycle rules and a PostgreSQL product catalogue. Order persistence, HTTP endpoints and the worker are still pending.

## Verify locally

Install uv and run these commands from the repository root. The project pins Python 3.13.

```sh
uv sync --locked
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
```

The unit suite runs without a database. The integration test skips unless TEST_DATABASE_URL is set.

## Lifecycle

Orders start in PENDING. Fulfillment advances one step at a time through PROCESSING, SHIPPED and DELIVERED. Cancellation is a separate command available only while pending. Repeating a successful cancellation or requesting the current fulfillment state returns the same state.

The [domain policy](src/order_processing/domain/orders.py) is pure. Callers must skip writes and history entries for unchanged states. A persistence adapter must also condition writes on the state it read to prevent concurrent updates from overwriting each other.

[AI collaboration notes](docs/ai-usage.md)

## PostgreSQL catalogue

Use an empty disposable PostgreSQL 17 database. In PowerShell, replace the placeholders with your local test connection details.

```powershell
$env:DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@localhost:5432/orders_test"
$env:TEST_DATABASE_URL = $env:DATABASE_URL
uv run alembic upgrade head
uv run alembic check
uv run pytest -q
```

Alembic uses a synchronous CLI connection. The integration test uses async Psycopg. The migration seeds three INR products. Prices must be positive and finite. Use a dedicated test database because the test expects the original seed prices.
