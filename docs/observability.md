# Observability

[Quick start](../README.md) · [Worker operations](operations.md) · [Dashboard configuration](../monitoring/orders.json)

The API and worker emit JSON application logs. Prometheus scrapes metrics from each process. OpenTelemetry exports traces to Tempo over HTTP. Grafana queries both data sources. The monitoring profile requires free localhost port 3000.

## Enable monitoring

1. Complete [setup](../README.md). In the generated `.env`, set `OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo:4318`. The profile starts Tempo, while this setting enables trace export.
2. Start the services and generate activity from the project root.

```sh
docker compose --profile observability up -d --build --wait
docker compose --profile observability ps -a
python scripts/demo.py
```

3. Open [Grafana](http://localhost:3000) and sign in as `admin` with `GRAFANA_PASSWORD`. This password is independent of the order API administrator password.
4. Open the [Order processing dashboard](http://localhost:3000/d/orders). Select **Last 15 minutes**. Allow time for discovery and at least two scrapes. Run the demo again to produce a second set of events.

## Read the panels

| Panel | Interpretation |
|---|---|
| Requests / second | Rate across API routes. Health checks can produce traffic even when idle. |
| HTTP p95 (seconds) | Estimated 95th percentile from histogram buckets over the last minute. |
| HTTP errors / second | Includes 4xx and 5xx. The intentional late cancellation in the demo generates a 409. |
| Transitions by status | Committed transitions since process startup, grouped by target status. |
| Pending at last sweep | Sampled backlog, which can lag current database state. |
| Replays | Successful replay count. A replay should not increase the creation count. |
| Sweep failures | Look for increases and correlate with worker logs. |
| Last successful sweep age (seconds) | Compare with the configured interval. Before the first successful sweep the timestamp is zero. |
| Sweep duration (mean seconds) | Mean over ten minutes. Sustained durations near the interval can delay processing. |

The dashboard aggregates replicas. A recent success on one worker can mask a stalled peer. In **Explore → Prometheus**, run `up{job="orders"}` to inspect each discovered target. Use `orders_last_sweep_timestamp > 0` to identify processes reporting successful sweeps. Counters can reset on restart. Use the audit table for historical totals.

## Follow an order

1. Copy the X-Correlation-ID from a successful order change in Swagger. Open the order history and match the event by correlation_id. Replays and same-state requests do not write new events.
2. Inspect application logs in another terminal.

```sh
docker compose logs --tail=100 api worker
```

3. Match the correlation ID to a transition or sweep event. Copy its nonzero trace_id. The worker creates a separate trace for a sweep, which may include multiple orders.
4. In Grafana **Explore**, select **Tempo** and choose **TraceQL**. Paste the trace ID and run the query. Alternatively select **Search** and filter by service `orders-api` or `orders-worker`. Inspect HTTP, SQL and sweep durations.

## Diagnose missing telemetry

```sh
docker compose --profile observability logs --tail=50 prometheus tempo grafana
```

- **Missing metrics** — Confirm both runtime services are up. [Prometheus](../monitoring/prometheus.yml) refreshes DNS targets every ten seconds and scrapes every five seconds. Metrics listen on port 9100 inside the network.
- **Missing traces** — Check the exporter setting, recreate the API and worker with the profile enabled, then generate new traffic. A zero trace ID indicates no active trace context.
- **Missing dashboard** — Check the [provider](../monitoring/dashboards.yaml) and [data sources](../monitoring/datasources.yaml). Inspect Grafana provisioning logs. Prometheus and Tempo have no host port bindings.

## Disable monitoring

Clear the exporter value in .env. The following sequence briefly stops the application, removes monitoring containers and starts the core stack again. PostgreSQL data persists. Treat monitoring data as ephemeral.

```sh
docker compose --profile observability down
docker compose up -d --wait
```
