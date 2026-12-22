import hashlib
import json
from datetime import timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from .auth import Actor, decode_cursor, encode_cursor
from .config import Settings
from .domain.orders import OrderStatus, advance, cancel
from .infrastructure.repository import create, find, hydrate, visible
from .infrastructure.tables import history, orders, replays
from .schemas import Change, CreateOrder, Event, Order, Page, Problem


async def apply(
    conn: AsyncConnection,
    actor: Actor,
    oid: UUID | None,
    command: CreateOrder | Change | None,
    correlation: UUID,
) -> tuple[Order, bool]:
    previous = None
    if isinstance(command, CreateOrder):
        row = await create(conn, actor, command)
    else:
        if oid is None:
            raise ValueError("Order ID required")
        row = await find(conn, actor, oid, lock=True)
        previous = OrderStatus(row["status"])
        target = (
            cancel(previous) if command is None else advance(previous, command.status)
        )
        if previous == target:
            return (await hydrate(conn, [row]))[0], False
        update = (
            orders.update()
            .where(orders.c.id == oid, orders.c.status == previous)
            .values(status=target, updated_at=sa.func.statement_timestamp())
            .returning(*orders.c)
        )
        row = (await conn.execute(update)).mappings().one()
    await conn.execute(
        history.insert().values(
            order_id=row["id"],
            previous_status=previous,
            status=row["status"],
            actor=actor.name,
            actor_id=actor.id,
            source="API",
            correlation_id=correlation,
            occurred_at=row["updated_at"],
        )
    )
    return (await hydrate(conn, [row]))[0], True


class OrderService:
    def __init__(self, db: AsyncEngine, settings: Settings):
        self.db = db
        self.settings = settings

    async def mutate(
        self,
        actor: Actor,
        key: str,
        correlation: UUID,
        command: CreateOrder | Change | None,
        oid: UUID | None = None,
    ) -> tuple[Order, bool, bool]:
        """Return representation, replay flag and whether a new history entry was written."""
        if isinstance(command, Change) and not actor.admin:
            raise Problem(403, "FORBIDDEN", "Administrator required")
        operation = (
            "create"
            if oid is None
            else f"{oid}/{'cancel' if command is None else 'status'}"
        )
        payload = command.model_dump(mode="json") if command else {}
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()
        ).hexdigest()
        identity = {"caller": actor.id, "operation": operation, "key": key}
        expires = sa.func.now() + timedelta(hours=self.settings.retention)
        async with self.db.begin() as conn:
            # A competing insert waits for the first transaction, including its response.
            claim = insert(replays).values(
                **identity, digest=digest, expires_at=expires
            )
            statement = claim.on_conflict_do_update(
                index_elements=list(replays.primary_key.columns),
                set_={"digest": digest, "expires_at": expires, "response": sa.null()},
                where=replays.c.expires_at <= sa.func.now(),
            ).returning(replays.c.key)
            if await conn.scalar(statement) is None:
                saved = (
                    await conn.execute(sa.select(replays).filter_by(**identity))
                ).one()
                if saved.digest != digest:
                    raise Problem(
                        409,
                        "KEY_REUSED",
                        "Idempotency key used with a different payload",
                    )
                return Order.model_validate(saved.response), True, False
            result, changed = await apply(conn, actor, oid, command, correlation)
            await conn.execute(
                replays.update()
                .filter_by(**identity)
                .values(response=result.model_dump(mode="json"))
            )
            return result, False, changed

    async def get(self, actor: Actor, oid: UUID) -> Order:
        async with self.db.connect() as conn:
            return (await hydrate(conn, [await find(conn, actor, oid)]))[0]

    async def events(self, actor: Actor, oid: UUID) -> list[Event]:
        async with self.db.connect() as conn:
            await find(conn, actor, oid)
            result = await conn.execute(
                sa.select(history)
                .where(history.c.order_id == oid)
                .order_by(history.c.id)
            )
            return [Event.model_validate(row) for row in result.mappings()]

    async def page(
        self, actor: Actor, status: OrderStatus | None, limit: int, cursor: str | None
    ) -> Page:
        scope = f"{actor.scope}:{status}"
        query = sa.select(orders).where(visible(actor))
        if status:
            query = query.where(orders.c.status == status)
        if cursor is not None:
            position = decode_cursor(self.settings.secret, scope, cursor)
            query = query.where(sa.tuple_(orders.c.created_at, orders.c.id) < position)
        query = query.order_by(orders.c.created_at.desc(), orders.c.id.desc()).limit(
            limit + 1
        )
        async with self.db.connect() as conn:
            rows = (await conn.execute(query)).mappings().all()
            page = await hydrate(conn, rows[:limit])
        more = len(rows) > limit
        token = (
            encode_cursor(self.settings.secret, scope, page[-1].created_at, page[-1].id)
            if more
            else None
        )
        return Page(items=page, limit=limit, has_next=more, next_cursor=token)
