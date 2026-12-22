import json
import logging
import os
from typing import Any

from opentelemetry import trace
from prometheus_client import Counter, Gauge, Histogram
from sqlalchemy.ext.asyncio import AsyncEngine

requests = Histogram(
    "orders_http_seconds", "HTTP duration", ["route", "method", "status"]
)
changes = Counter("orders_changes", "Committed transitions", ["status"])
replayed = Counter("orders_replays", "Successful request replays")
sweeps = Histogram("orders_sweep_seconds", "Sweep duration")
failures = Counter("orders_sweep_failures", "Failed sweeps")
backlog = Gauge("orders_pending", "Pending at last sweep")
last_success = Gauge("orders_last_sweep_timestamp", "Last successful sweep")
logger = logging.getLogger("orders")
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
logger.propagate = False


def log(event: str, **fields: Any) -> None:
    span = trace.get_current_span().get_span_context()
    logger.info(
        json.dumps(
            {"event": event, "trace_id": format(span.trace_id, "032x"), **fields},
            default=str,
        )
    )


def instrument(db: AsyncEngine, service: str) -> None:
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    SQLAlchemyInstrumentor().instrument(engine=db.sync_engine)
