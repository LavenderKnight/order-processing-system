import asyncio
import os
import signal
import time
from datetime import UTC, datetime
from uuid import uuid4

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from opentelemetry import trace
from prometheus_client import start_http_server
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from . import telemetry as metrics
from .config import Settings
from .domain.orders import OrderStatus, advance

BATCH = text("""
WITH candidates AS (
 SELECT id FROM orders
 WHERE status='PENDING' AND created_at <= :cutoff
 ORDER BY created_at,id LIMIT :size FOR UPDATE SKIP LOCKED
), moved AS (
 UPDATE orders o SET status=:target, updated_at=statement_timestamp()
 FROM candidates c WHERE o.id=c.id AND o.status='PENDING'
 RETURNING o.id,o.status,o.updated_at
)
INSERT INTO order_history(order_id,previous_status,status,actor,source,correlation_id,occurred_at)
SELECT id,'PENDING',status,'SYSTEM','SCHEDULER',:cid,updated_at FROM moved
RETURNING order_id
""")


async def sweep(db: AsyncEngine, size: int, cutoff: datetime | None = None) -> int:
    cid = uuid4()
    start = time.monotonic()
    count = 0
    target = advance(OrderStatus.PENDING, OrderStatus.PROCESSING)
    with trace.get_tracer(__name__).start_as_current_span("orders.sweep"):
        try:
            if cutoff is None:
                async with db.connect() as conn:
                    cutoff = (await conn.execute(text("SELECT now()"))).scalar_one()
            while True:
                async with db.begin() as conn:
                    result = await conn.execute(
                        BATCH,
                        {
                            "size": size,
                            "cutoff": cutoff,
                            "cid": cid,
                            "target": target.value,
                        },
                    )
                    moved = len(result.all())
                count += moved
                metrics.changes.labels(target).inc(moved)
                if moved < size:
                    break
            while True:
                async with db.begin() as conn:
                    expired = await conn.execute(
                        text("""
                        DELETE FROM idempotency WHERE (caller,operation,key) IN
                        (SELECT caller,operation,key FROM idempotency WHERE expires_at<=:cutoff
                         ORDER BY expires_at LIMIT :size FOR UPDATE SKIP LOCKED)
                        RETURNING 1"""),
                        {"cutoff": cutoff, "size": size},
                    )
                    if len(expired.all()) < size:
                        break
            async with db.connect() as conn:
                metrics.backlog.set(
                    (
                        await conn.execute(
                            text("SELECT count(*) FROM orders WHERE status='PENDING'")
                        )
                    ).scalar_one()
                )
            metrics.last_success.set_to_current_time()
            metrics.log(
                "sweep",
                count=count,
                cutoff=cutoff,
                correlation_id=cid,
                seconds=time.monotonic() - start,
            )
            return count
        except Exception as exc:
            metrics.failures.inc()
            metrics.log("sweep_failed", error=type(exc).__name__, correlation_id=cid)
            raise
        finally:
            metrics.sweeps.observe(time.monotonic() - start)


async def main() -> None:
    settings = Settings.load()
    db = settings.database()
    metrics.instrument(db, "orders-worker")
    if os.getenv("METRICS_PORT"):
        start_http_server(int(os.environ["METRICS_PORT"]))
    stop = asyncio.Event()
    idle = asyncio.Event()
    idle.set()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    async def run() -> None:
        idle.clear()
        try:
            boundary = int(time.time()) // settings.interval * settings.interval
            await sweep(db, settings.batch, datetime.fromtimestamp(boundary, UTC))
        finally:
            idle.set()

    scheduler = AsyncIOScheduler(timezone=UTC)
    scheduler.add_job(
        run,
        "interval",
        seconds=settings.interval,
        start_date=datetime(1970, 1, 1, tzinfo=UTC),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=settings.interval,
    )
    scheduler.start()
    try:
        await stop.wait()
    finally:
        scheduler.pause()
        await idle.wait()
        scheduler.shutdown()
        await db.dispose()


if __name__ == "__main__":
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(main())
