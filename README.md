# Order processing system

The first increment implements the order lifecycle. HTTP endpoints, persistence and the worker are still pending.

## Verify locally

Install uv and run these commands from the repository root. The project pins Python 3.13.

```sh
uv sync --locked
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
```

No database or environment variables are needed for these tests.

## Lifecycle

Orders start in PENDING. Fulfillment advances one step at a time through PROCESSING, SHIPPED and DELIVERED. Cancellation is a separate command available only while pending. Repeating a successful cancellation or requesting the current fulfillment state returns the same state.

The [domain policy](src/order_processing/domain/orders.py) is pure. Callers must skip writes and history entries for unchanged states. A persistence adapter must also condition writes on the state it read to prevent concurrent updates from overwriting each other.

[AI collaboration notes](docs/ai-usage.md)
